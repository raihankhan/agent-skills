#!/usr/bin/env python3
"""Read the CI status of a pull request or merge request.

Returns every check run with its name, state and — crucially — the *first*
error, not the tail of the log. The first error is the one that caused the
failure; everything after it is usually noise.

Exit codes:
  0  the checks were read; the JSON on stdout describes them
  1  the forge refused, or the request could not be made
  2  bad usage
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap  # noqa: E402

bootstrap.add_shared_to_path(os.path.dirname(os.path.abspath(__file__)))

from _shared.forge import (  # noqa: E402
    ForgeError,
    api_call,
    gitlab_project_path,
    json_field,
    parse_json,
    repo_slug,
    resolve_provider,
)

# GitHub check conclusion -> our vocabulary. A conclusion of None means the
# check is still running.
GITHUB_STATES = {
    "success": "passed",
    "failure": "failed",
    "timed_out": "failed",
    "cancelled": "cancelled",
    "skipped": "skipped",
    "neutral": "passed",
    "action_required": "failed",
    "startup_failure": "failed",
    "stale": "failed",
}

# GitLab job status -> our vocabulary.
GITLAB_STATES = {
    "success": "passed",
    "passed": "passed",
    "failed": "failed",
    "failure": "failed",
    "canceled": "cancelled",
    "cancelled": "cancelled",
    "skipped": "skipped",
    "pending": "pending",
    "running": "pending",
    "created": "pending",
    "manual": "pending",
    "scheduled": "pending",
}


def github_head_sha(cli: str, repo: str, number: int) -> str:
    """Resolve the head commit of a pull request.

    The `refs/pull/N` git ref is deleted once a PR is closed, so the
    head SHA is read off the PR itself instead. That works for open and
    closed PRs alike.
    """
    code, out = api_call([cli, "api", f"repos/{repo}/pulls/{number}"])
    if code != 0:
        raise ForgeError(out.strip() or "could not read the pull request")
    data = parse_json(out) or {}
    return (data.get("head") or {}).get("sha", "")


def github_checks(cli: str, repo: str, number: int) -> list[dict]:
    """List the check runs on a GitHub pull request."""
    head_sha = github_head_sha(cli, repo, number)
    if not head_sha:
        raise ForgeError("could not resolve the head commit of the pull request")

    code, out = api_call([cli, "api", f"repos/{repo}/commits/{head_sha}/check-runs"])
    if code != 0:
        raise ForgeError(out.strip() or "could not read the check runs")

    data = parse_json(out) or {}
    runs = data.get("check_runs", []) if isinstance(data, dict) else []

    results = []
    for run in runs:
        conclusion = run.get("conclusion")
        state = "pending" if conclusion is None else GITHUB_STATES.get(
            conclusion, "failed" if conclusion else "pending"
        )
        results.append(
            {
                "name": run.get("name", ""),
                "state": state,
                "conclusion": conclusion,
                "url": run.get("html_url", ""),
                "id": str(run.get("id", "")),
                "workflow": (run.get("app") or {}).get("slug", ""),
            }
        )

    # Status contexts (from the older status API) can also gate a merge.
    status_cmd = [cli, "api", f"repos/{repo}/commits/{head_sha}/status"]
    code, out = api_call(status_cmd)
    if code == 0:
        data = parse_json(out) or {}
        for context in (data.get("statuses") or []):
            results.append(
                {
                    "name": context.get("context", ""),
                    "state": GITLAB_STATES.get(context.get("state", ""), "failed"),
                    "conclusion": context.get("state", ""),
                    "url": context.get("target_url", ""),
                    "id": "",
                    "workflow": "",
                }
            )
    return results


def github_run_logs(cli: str, repo: str, run_id: str) -> str:
    """Fetch the log text of a GitHub Actions run."""
    if not run_id:
        return ""
    code, out = api_call([cli, "api", f"repos/{repo}/actions/runs/{run_id}/logs"])
    if code != 0:
        return ""
    # The logs endpoint returns plain text; api_call concatenates stdout and
    # stderr, and the log can be large, so this is truncated to the part
    # that matters.
    return out


def github_first_error(cli: str, repo: str, check: dict) -> str:
    """Extract the first error from a failed GitHub check."""
    run_id = check.get("id") or ""
    if not run_id:
        return ""
    logs = github_run_logs(cli, repo, run_id)
    return first_error(logs)


def gitlab_jobs(cli: str, repo: str, number: int) -> list[dict]:
    """List the pipeline jobs on a GitLab merge request."""
    project = gitlab_project_path(repo)
    cmd = [cli, "api", f"projects/{project}/merge_requests/{number}/pipelines"]
    code, out = api_call(cmd)
    if code != 0:
        raise ForgeError(out.strip() or "could not read the pipelines")

    data = parse_json(out) or []
    pipelines = data if isinstance(data, list) else []

    if not pipelines:
        return []

    latest = pipelines[0]
    pipeline_id = latest.get("id")

    jobs_cmd = [
        cli,
        "api",
        f"projects/{project}/pipelines/{pipeline_id}/jobs?per_page=100",
    ]
    code, out = api_call(jobs_cmd)
    if code != 0:
        raise ForgeError(out.strip() or "could not read the pipeline jobs")

    jobs = parse_json(out) or []
    results = []
    for job in jobs if isinstance(jobs, list) else []:
        results.append(
            {
                "name": job.get("name", ""),
                "state": GITLAB_STATES.get(job.get("status", ""), "failed"),
                "conclusion": job.get("status", ""),
                "url": job.get("web_url", ""),
                "id": str(job.get("id", "")),
                "workflow": (job.get("stage") or ""),
            }
        )
    return results


def gitlab_first_error(cli: str, repo: str, job: dict) -> str:
    """Fetch the trace of a failed GitLab job and pull out the first error."""
    job_id = job.get("id") or ""
    if not job_id:
        return ""
    project = gitlab_project_path(repo)
    code, out = api_call([cli, "api", f"projects/{project}/jobs/{job_id}/trace"])
    if code != 0:
        return ""
    return first_error(out)


# Patterns that mark the line where a failure actually happened. Ordered by
# how reliably they indicate the real cause.
ERROR_PATTERNS = (
    "##[error]",
    "ERROR:",
    "error:",
    "Error:",
    "FAILED",
    "FAIL:",
    "AssertionError",
    "panic:",
    "Traceback (most recent call last)",
    "FAIL\t",
    "npm ERR!",
    "yarn error",
    "Error: [",
    "##[group]Error",
    "exit code 1",
    "exited with 1",
    "--- FAIL:",
    "FAILURE:",
    "build failed",
    "compilation failed",
    "cannot find",
    "undefined:",
    "SyntaxError",
    "TypeError",
    "ReferenceError",
)


ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|\x1b\][^\x07]*\x07")


def first_error(text: str, max_lines: int = 40) -> str:
    """Return the first error in a log, with a little context after it.

    The first error is the cause. Everything printed after it is usually a
    cascade — one broken import produces hundreds of downstream failures, and
    reading the tail of the log is how people end up fixing the wrong thing.
    """
    if not text:
        return ""

    # GitLab traces are wrapped in colour codes; strip them so the patterns
    # match and the returned error is readable.
    text = ANSI_RE.sub("", text)
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if any(pattern in line for pattern in ERROR_PATTERNS):
            start = index
            # Include a little leading context, but not so much that the
            # actual error gets buried.
            context_before = max(0, start - 3)
            window = lines[context_before : start + max_lines]
            return "\n".join(window).strip()

    # No pattern matched — fall back to the tail, which is where a bare
    # stack trace usually is.
    return "\n".join(lines[-max_lines:]).strip()


def summarize(checks: list[dict]) -> dict:
    """Count the check states and say whether the gate is closed."""
    counts: dict[str, int] = {}
    for check in checks:
        counts[check["state"]] = counts.get(check["state"], 0) + 1

    failed = [c for c in checks if c["state"] == "failed"]
    pending = [c for c in checks if c["state"] == "pending"]

    if failed:
        status = "failing"
    elif pending:
        status = "running"
    elif checks:
        status = "passing"
    else:
        status = "no-checks"

    return {
        "status": status,
        "total": len(checks),
        "counts": counts,
        "failing": failed,
        "pending": pending,
        "allPassed": bool(checks) and not failed and not pending,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pr", required=True, help="PR/MR number.")
    parser.add_argument("--repo", default="", help="host/project/repo. Empty = current repo.")
    parser.add_argument("--provider", choices=["github", "gitlab"], default="")
    parser.add_argument("--host", default="")
    parser.add_argument(
        "--include-logs",
        action="store_true",
        help="Fetch the failing check's log and include its first error.",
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
    number = args.pr

    if args.dry_run:
        print(
            json.dumps(
                {"provider": provider, "cli": cli, "repo": repo, "pr": number},
                indent=2,
            )
        )
        return 0

    try:
        if provider == "github":
            checks = github_checks(cli, repo, int(number))
        else:
            checks = gitlab_jobs(cli, repo, int(number))
    except ForgeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.include_logs:
        for check in checks:
            if check["state"] != "failed":
                continue
            if provider == "github":
                check["firstError"] = github_first_error(cli, repo, check)
            else:
                check["firstError"] = gitlab_first_error(cli, repo, check)

    result = summarize(checks)
    result["provider"] = provider
    result["repo"] = repo
    result["pr"] = number
    result["checks"] = checks

    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
