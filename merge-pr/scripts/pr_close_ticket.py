#!/usr/bin/env python3
"""Close the Jira ticket linked to a merged pull request.

The ticket is the tracker for the change, so a merge that leaves the
ticket open is not finished. This finds the ticket — from the PR/MR body,
its title, or an explicit key — and moves it to Done.

It uses `acli`, the same tool `ship-change` uses to create tickets, so the
two agree on the project, the board and the issue type.

Exit codes:
  0  the ticket was transitioned to Done
  1  acli refused, or no ticket could be found
  2  bad usage
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap  # noqa: E402

bootstrap.add_shared_to_path(os.path.dirname(os.path.abspath(__file__)))

from _shared.forge import (  # noqa: E402
    ForgeError,
    api_call,
    gitlab_project_path,
    parse_json,
    repo_slug,
    resolve_provider,
)

# A Jira key: two or more uppercase letters, a dash, a number.
JIRA_KEY_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,}-\d+)\b")

# The states that mean "done", across Jira's different configurations.
DONE_STATES = ("Done", "Closed", "Resolved", "Completed")


def run_acli(args: list[str]) -> tuple[int, str]:
    cmd = ["acli", "jira"] + [str(part) for part in args]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=120
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)
    return result.returncode, (result.stdout or "") + (result.stderr or "")


def pr_body(cli: str, provider: str, repo: str, number: int) -> str:
    """The title and body of the PR/MR, as one string."""
    if provider == "github":
        code, out = api_call([cli, "api", f"repos/{repo}/pulls/{number}"])
    else:
        project = gitlab_project_path(repo)
        code, out = api_call([cli, "api", f"projects/{project}/merge_requests/{number}"])
    if code != 0:
        return ""
    data = parse_json(out) or {}
    title = data.get("title", "") or ""
    body = data.get("body") or data.get("description") or ""
    return f"{title}\n{body}"


def find_ticket(text: str) -> str:
    """Find a Jira key in a PR title or body."""
    match = JIRA_KEY_RE.search(text or "")
    return match.group(1) if match else ""


def get_transitions(key: str) -> list[dict]:
    code, out = run_acli(["workitem", "transitions", key, "--json"])
    if code != 0:
        return []
    data = parse_json(out)
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for field in ("transitions", "values", "items"):
            if isinstance(data.get(field), list):
                return data[field]
    return []


def transition_to_done(key: str, status: str) -> tuple[bool, str]:
    """Move the work item to a done state.

    The transition is looked up by name, because the transition id
    differs between Jira configurations and the name is stable.
    """
    transitions = get_transitions(key)
    if not transitions:
        return False, f"could not read the transitions for {key}"

    target = None
    for transition in transitions:
        name = (transition.get("name") or "").strip()
        if name.lower() == status.lower():
            target = transition
            break

    if target is None:
        # Fall back to the transition whose destination state looks done.
        for transition in transitions:
            destination = (transition.get("to") or {}).get("name", "")
            if destination.lower() in [s.lower() for s in DONE_STATES]:
                target = transition
                break

    if target is None:
        available = ", ".join(
            (t.get("name") or "") for t in transitions if t.get("name")
        )
        return False, (
            f"no '{status}' transition on {key} — available: {available or 'none'}"
        )

    transition_id = target.get("id") or target.get("transitionId")
    code, out = run_acli(
        ["workitem", "transition", key, "--transition", str(transition_id)]
    )
    if code != 0:
        return False, out.strip() or "the transition was refused"
    return True, (target.get("name") or status)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pr", required=True, help="PR/MR number.")
    parser.add_argument("--repo", default="", help="host/project/repo. Empty = current repo.")
    parser.add_argument("--provider", choices=["github", "gitlab"], default="")
    parser.add_argument("--host", default="")
    parser.add_argument(
        "--ticket",
        default="",
        help="The Jira key. Empty = find one in the PR title or body.",
    )
    parser.add_argument(
        "--status",
        default="Done",
        help="The status to move the ticket to. Default: Done.",
    )
    parser.add_argument(
        "--comment",
        default="",
        help="A comment to leave on the ticket before closing it.",
    )
    parser.add_argument(
        "--no-close",
        action="store_true",
        help="Find the ticket but do not transition it.",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    try:
        info = resolve_provider(
            repo=None,
            remote="origin",
            provider=args.provider,
            host=args.host,
        )
    except ForgeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    provider = info["provider"]
    cli = info["cli"]
    repo = args.repo or repo_slug(info)
    number = int(args.pr)

    if args.dry_run:
        print(
            json.dumps(
                {"provider": provider, "repo": repo, "pr": number, "status": args.status},
                indent=2,
            )
        )
        return 0

    key = args.ticket
    if not key:
        key = find_ticket(pr_body(cli, provider, repo, number))

    if not key:
        print(
            f"no Jira ticket found for PR/MR {number} — pass --ticket to name one",
            file=sys.stderr,
        )
        return 1

    result = {"ticket": key, "status": args.status}

    if args.comment:
        code, out = run_acli(["workitem", "comment", key, "--body", args.comment])
        result["commentPosted"] = code == 0
        if code != 0:
            result["commentError"] = out.strip()

    if args.no_close:
        result["closed"] = False
        result["reason"] = "--no-close was passed"
        print(json.dumps(result, indent=2))
        return 0

    ok, detail = transition_to_done(key, args.status)
    result["closed"] = ok
    result["transition"] = detail

    if not ok:
        print(json.dumps(result, indent=2))
        print(detail, file=sys.stderr)
        return 1

    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
