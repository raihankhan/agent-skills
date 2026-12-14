#!/usr/bin/env python3
"""Set up an isolated worktree for reproducing a CI failure.

The point of this script is to answer one question: does this failure
belong to the change, or was it already broken?

It creates a throwaway worktree at the PR's head commit and reports the
base commit too, so the agent can check out the base and run the same
command. If the failure reproduces on the base, it is not caused by the
change — that distinction is the difference between a fix and a wild goose
chase.

The worktree is created detached, so no branch is created or moved.

Exit codes:
  0  the worktree was created and its paths are printed
  1  the worktree could not be created
  2  bad usage
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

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


def git(args: list[str], cwd: str | None = None) -> tuple[int, str]:
    try:
        result = subprocess.run(
            ["git"] + [str(a) for a in args],
            capture_output=True,
            text=True,
            timeout=60,
            cwd=cwd,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)
    return result.returncode, (result.stdout or "") + (result.stderr or "")


def pr_commits(cli: str, provider: str, repo: str, number: int) -> dict:
    """Get the head and base commits of a PR/MR."""
    if provider == "github":
        code, out = api_call(
            [cli, "api", f"repos/{repo}/pulls/{number}"]
        )
    else:
        project = gitlab_project_path(repo)
        code, out = api_call(
            [cli, "api", f"projects/{project}/merge_requests/{number}"]
        )
    if code != 0:
        raise ForgeError(out.strip() or "could not read the merge request")

    data = parse_json(out) or {}
    if provider == "github":
        head = (data.get("head") or {}).get("sha", "")
        base = (data.get("base") or {}).get("sha", "")
        head_ref = (data.get("head") or {}).get("ref", "")
        base_ref = (data.get("base") or {}).get("ref", "")
    else:
        head = (data.get("sha") or "")
        base = (data.get("diff_refs") or {}).get("base_sha", "")
        head_ref = (data.get("source_branch") or "")
        base_ref = (data.get("target_branch") or "")

    return {
        "headSha": head,
        "baseSha": base,
        "headRef": head_ref,
        "baseRef": base_ref,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pr", required=True, help="PR/MR number.")
    parser.add_argument("--repo", default="", help="host/project/repo. Empty = current repo.")
    parser.add_argument("--provider", choices=["github", "gitlab"], default="")
    parser.add_argument("--host", default="")
    parser.add_argument(
        "--path",
        default="",
        help="Where to create the worktree. Default: a temp directory.",
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="Do not remove an existing worktree at the target path.",
    )
    parser.add_argument(
        "--remove",
        action="store_true",
        help="Remove the worktree instead of creating it.",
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
                {"provider": provider, "cli": cli, "repo": repo, "pr": number},
                indent=2,
            )
        )
        return 0

    target = args.path or os.path.join(
        tempfile.gettempdir(), f"fix-ci-{repo.replace('/', '-')}-{number}"
    )

    if args.remove:
        code, out = git(["worktree", "remove", "--force", target])
        if code != 0:
            print(out.strip() or f"could not remove {target}", file=sys.stderr)
            return 1
        print(json.dumps({"removed": target}, indent=2))
        return 0

    try:
        commits = pr_commits(cli, provider, repo, number)
    except ForgeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if not commits["headSha"]:
        print("could not resolve the head commit of the merge request", file=sys.stderr)
        return 1

    # Clear a stale worktree left behind by an earlier run.
    if os.path.isdir(target):
        if not args.keep:
            git(["worktree", "remove", "--force", target])
            if os.path.isdir(target):
                shutil.rmtree(target, ignore_errors=True)
        else:
            print(
                f"{target} already exists — pass a different --path or drop --keep",
                file=sys.stderr,
            )
            return 1

    code, out = git(["worktree", "add", "--detach", target, commits["headSha"]])
    if code != 0:
        print(out.strip() or f"could not create a worktree at {target}", file=sys.stderr)
        return 1

    result = {
        "worktree": target,
        "headSha": commits["headSha"],
        "baseSha": commits["baseSha"],
        "headRef": commits["headRef"],
        "baseRef": commits["baseRef"],
        "provider": provider,
        "repo": repo,
        "pr": number,
        "commands": {
            "atHead": f"cd {target} && <your failing command>",
            "atBase": f"git -C {target} checkout --detach {commits['baseSha']} && cd {target} && <your failing command>",
        },
    }
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
