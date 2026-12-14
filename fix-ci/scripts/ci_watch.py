#!/usr/bin/env python3
"""Wait for the CI checks on a PR/MR to finish, and report the result.

Used after a fix is pushed: the loop does not end until the checks have
actually run and their real state is known. Polling stops as soon as every
check has left the pending state, or when the timeout expires.

Exit codes:
  0  every check passed
  1  at least one check failed, or the timeout expired while checks were
     still running (the JSON on stdout says which)
  2  bad usage
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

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


def github_status(cli: str, repo: str, number: int) -> dict:
    """The combined status of a GitHub PR's head commit."""
    code, out = api_call([cli, "api", f"repos/{repo}/pulls/{number}"])
    if code != 0:
        raise ForgeError(out.strip() or "could not read the pull request")
    data = parse_json(out) or {}
    head = (data.get("head") or {}).get("sha", "")
    if not head:
        raise ForgeError("could not resolve the head commit")

    code, out = api_call([cli, "api", f"repos/{repo}/commits/{head}/check-runs"])
    if code != 0:
        raise ForgeError(out.strip() or "could not read the check runs")
    checks = parse_json(out) or {}
    runs = checks.get("check_runs", []) if isinstance(checks, dict) else []

    states = []
    for run in runs:
        conclusion = run.get("conclusion")
        if conclusion is None:
            state = "pending"
        elif conclusion == "success":
            state = "passed"
        elif conclusion == "skipped":
            state = "skipped"
        elif conclusion == "cancelled":
            state = "cancelled"
        else:
            state = "failed"
        states.append({"name": run.get("name", ""), "state": state, "url": run.get("html_url", "")})

    code, out = api_call([cli, "api", f"repos/{repo}/commits/{head}/status"])
    if code == 0:
        data = parse_json(out) or {}
        context_states = {
            "success": "passed",
            "pending": "pending",
            "failure": "failed",
            "error": "failed",
        }
        for context in data.get("statuses") or []:
            raw = context.get("state", "")
            states.append(
                {
                    "name": context.get("context", ""),
                    "state": context_states.get(raw, "failed"),
                    "url": context.get("target_url", ""),
                }
            )

    return {
        "checks": states,
        "headSha": head,
        "mergeableState": data.get("mergeable_state", ""),
    }


def gitlab_status(cli: str, repo: str, number: int) -> dict:
    """The pipeline status of a GitLab MR."""
    project = gitlab_project_path(repo)
    code, out = api_call([cli, "api", f"projects/{project}/merge_requests/{number}"])
    if code != 0:
        raise ForgeError(out.strip() or "could not read the merge request")
    mr = parse_json(out) or {}
    head = mr.get("sha", "")

    code, out = api_call([cli, "api", f"projects/{project}/merge_requests/{number}/pipelines"])
    if code != 0:
        raise ForgeError(out.strip() or "could not read the pipelines")
    pipelines = parse_json(out) or []
    if not pipelines:
        return {"checks": [], "headSha": head, "mergeableState": "no-pipeline"}

    pipeline = pipelines[0]
    pipeline_id = pipeline.get("id")

    code, out = api_call([cli, "api", f"projects/{project}/pipelines/{pipeline_id}/jobs?per_page=100"])
    if code != 0:
        raise ForgeError(out.strip() or "could not read the pipeline jobs")
    jobs = parse_json(out) or []

    mapping = {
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
    states = [
        {
            "name": job.get("name", ""),
            "state": mapping.get(job.get("status", ""), "failed"),
            "url": job.get("web_url", ""),
        }
        for job in (jobs if isinstance(jobs, list) else [])
    ]

    return {
        "checks": states,
        "headSha": head,
        "mergeableState": pipeline.get("status", ""),
        "pipelineId": pipeline_id,
    }


def summarize(checks: list[dict]) -> dict:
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
        "counts": counts,
        "failing": failed,
        "pending": pending,
        "passed": [c for c in checks if c["state"] == "passed"],
        "allPassed": bool(checks) and not failed and not pending,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pr", required=True, help="PR/MR number.")
    parser.add_argument("--repo", default="", help="host/project/repo. Empty = current repo.")
    parser.add_argument("--provider", choices=["github", "gitlab"], default="")
    parser.add_argument("--host", default="")
    parser.add_argument(
        "--timeout",
        type=int,
        default=1800,
        help="How long to wait, in seconds. Default 1800 (30 minutes).",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=30,
        help="Seconds between polls. Default 30.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Check the status once and exit instead of waiting.",
    )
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

    deadline = time.time() + args.timeout
    result: dict = {}

    while True:
        try:
            if provider == "github":
                status = github_status(cli, repo, number)
            else:
                status = gitlab_status(cli, repo, number)
        except ForgeError as exc:
            print(str(exc), file=sys.stderr)
            return 1

        result = summarize(status.get("checks", []))
        result["provider"] = provider
        result["repo"] = repo
        result["pr"] = number
        result["headSha"] = status.get("headSha", "")
        result["mergeableState"] = status.get("mergeableState", "")

        if args.once or result["status"] in ("passing", "failing", "no-checks"):
            break

        if time.time() >= deadline:
            result["timedOut"] = True
            break

        time.sleep(max(5, args.interval))

    print(json.dumps(result, indent=2))
    return 0 if result.get("allPassed") else 1


if __name__ == "__main__":
    sys.exit(main())
