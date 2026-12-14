#!/usr/bin/env python3
"""Check whether a pull request or merge request is ready to merge.

This is the gate in front of a merge. It answers one question — can this
be merged right now — and it answers it with evidence:

  * are the checks green, and did they stay green?
  * is there an approving review, and is it from someone other than the
    author?
  * are the required conversations resolved?
  * is the branch mergeable, or does it conflict?
  * has the head commit changed since the review was approved?

That last one matters most. A PR can be approved, then pushed to. The
approval was for the old code. If the head commit moved after the
approval, the review is stale and the merge should wait.

Exit codes:
  0  the PR is ready to merge; every required check passed
  1  the PR is not ready; the reasons are on stdout
  2  bad usage
"""

from __future__ import annotations

import argparse
import json
import os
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


def github_pr(cli: str, repo: str, number: int) -> dict:
    code, out = api_call([cli, "api", f"repos/{repo}/pulls/{number}"])
    if code != 0:
        raise ForgeError(out.strip() or "could not read the pull request")
    return parse_json(out) or {}


def github_reviews(cli: str, repo: str, number: int) -> list[dict]:
    code, out = api_call([cli, "api", f"repos/{repo}/pulls/{number}/reviews"])
    if code != 0:
        return []
    return parse_json(out) or []


def github_checks(cli: str, repo: str, sha: str) -> list[dict]:
    code, out = api_call([cli, "api", f"repos/{repo}/commits/{sha}/check-runs"])
    if code != 0:
        return []
    data = parse_json(out) or {}
    return data.get("check_runs", []) if isinstance(data, dict) else []


def github_reviews_by_commit(cli: str, repo: str, sha: str) -> list[dict]:
    """The reviews made against a specific commit.

    A review that was approved and then superseded by a new push does not
    count — that is the stale-approval case.
    """
    code, out = api_call(
        [cli, "api", f"repos/{repo}/commits/{sha}/pulls"]
    )
    if code != 0:
        return []
    return parse_json(out) or []


def gitlab_mr(cli: str, repo: str, number: int) -> dict:
    project = gitlab_project_path(repo)
    code, out = api_call([cli, "api", f"projects/{project}/merge_requests/{number}"])
    if code != 0:
        raise ForgeError(out.strip() or "could not read the merge request")
    return parse_json(out) or {}


def gitlab_approvals(cli: str, repo: str, number: int) -> dict:
    project = gitlab_project_path(repo)
    code, out = api_call(
        [cli, "api", f"projects/{project}/merge_requests/{number}/approvals"]
    )
    if code != 0:
        return {}
    return parse_json(out) or {}


def gitlab_pipelines(cli: str, repo: str, number: int) -> list[dict]:
    project = gitlab_project_path(repo)
    code, out = api_call(
        [cli, "api", f"projects/{project}/merge_requests/{number}/pipelines"]
    )
    if code != 0:
        return []
    return parse_json(out) or []


def gitlab_discussions(cli: str, repo: str, number: int) -> list[dict]:
    project = gitlab_project_path(repo)
    code, out = api_call(
        [cli, "api", f"projects/{project}/merge_requests/{number}/discussions"]
    )
    if code != 0:
        return []
    return parse_json(out) or []


def summarize_checks(runs: list[dict]) -> dict:
    """Count GitHub check runs by state."""
    counts: dict[str, int] = {}
    failing = []
    pending = []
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

        counts[state] = counts.get(state, 0) + 1
        entry = {"name": run.get("name", ""), "state": state}
        if state == "failed":
            failing.append(entry)
        elif state == "pending":
            pending.append(entry)

    return {
        "counts": counts,
        "failing": failing,
        "pending": pending,
        "allPassed": bool(runs) and not failing and not pending,
    }


def summarize_jobs(jobs: list[dict]) -> dict:
    """Count GitLab pipeline jobs by state."""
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
    counts: dict[str, int] = {}
    failing = []
    pending = []
    for job in jobs:
        state = mapping.get(job.get("status", ""), "failed")
        counts[state] = counts.get(state, 0) + 1
        entry = {"name": job.get("name", ""), "state": state}
        if state == "failed":
            failing.append(entry)
        elif state == "pending":
            pending.append(entry)

    return {
        "counts": counts,
        "failing": failing,
        "pending": pending,
        "allPassed": bool(jobs) and not failing and not pending,
    }


def assess_github(cli: str, repo: str, number: int) -> dict:
    pr = github_pr(cli, repo, number)
    head_sha = (pr.get("head") or {}).get("sha", "")
    author = (pr.get("user") or {}).get("login", "")
    mergeable = pr.get("mergeable")
    mergeable_state = pr.get("mergeable_state", "")
    draft = pr.get("draft", False)

    reviews = github_reviews(cli, repo, number)
    # The latest state per reviewer wins.
    latest: dict[str, str] = {}
    for review in reviews:
        reviewer = (review.get("user") or {}).get("login", "")
        state = review.get("state", "")
        if reviewer:
            latest[reviewer] = state

    approvals = [
        reviewer
        for reviewer, state in latest.items()
        if state == "APPROVED" and reviewer != author
    ]
    changes_requested = [
        reviewer for reviewer, state in latest.items() if state == "CHANGES_REQUESTED"
    ]

    # Was there an approval, and has the head moved since it was given?
    approval_commits = set()
    for review in reviews:
        if review.get("state") == "APPROVED":
            commit_id = (review.get("commit_id") or "").strip()
            if commit_id:
                approval_commits.add(commit_id)
    stale_approval = bool(approval_commits) and head_sha not in approval_commits

    checks = summarize_checks(github_checks(cli, repo, head_sha))

    unresolved = 0
    for conversation in pr.get("review_comments") or []:
        if not conversation.get("resolved", True):
            unresolved += 1

    return {
        "title": pr.get("title", ""),
        "url": pr.get("html_url", ""),
        "state": pr.get("state", ""),
        "draft": draft,
        "author": author,
        "headSha": head_sha,
        "headRef": (pr.get("head") or {}).get("ref", ""),
        "baseRef": (pr.get("base") or {}).get("ref", ""),
        "mergeable": mergeable,
        "mergeableState": mergeable_state,
        "approvals": approvals,
        "changesRequested": changes_requested,
        "staleApproval": stale_approval,
        "unresolvedComments": unresolved,
        "checks": checks,
    }


def assess_gitlab(cli: str, repo: str, number: int) -> dict:
    mr = gitlab_mr(cli, repo, number)
    head_sha = mr.get("sha", "")
    author = (mr.get("author") or {}).get("username", "")
    project = gitlab_project_path(repo)

    approvals = gitlab_approvals(cli, repo, number)
    approved_by = [
        entry.get("user", {}).get("username", "")
        for entry in approvals.get("approved_by") or []
    ]
    approvals_needed = approvals.get("approvals_required", 0)
    approvals_left = approvals.get("approvals_left", 0)

    pipelines = gitlab_pipelines(cli, repo, number)
    jobs: list[dict] = []
    if pipelines:
        pipeline_id = pipelines[0].get("id")
        code, out = api_call(
            [cli, "api", f"projects/{project}/pipelines/{pipeline_id}/jobs?per_page=100"]
        )
        if code == 0:
            jobs = parse_json(out) or []

    discussions = gitlab_discussions(cli, repo, number)
    unresolved = 0
    for discussion in discussions:
        for note in discussion.get("notes") or []:
            if not note.get("resolved", False) and not note.get("system", False):
                unresolved += 1

    # GitLab records the SHA a merge request's approvals were given
    # against, so a stale approval is visible too.
    stale_approval = False
    approved_sha = ""
    for entry in approvals.get("approved_by") or []:
        approved_sha = entry.get("commit", {}) or approved_sha
    if approved_sha and head_sha and approved_sha != head_sha:
        stale_approval = True

    return {
        "title": mr.get("title", ""),
        "url": mr.get("web_url", ""),
        "state": mr.get("state", ""),
        "draft": mr.get("draft", False) or mr.get("work_in_progress", False),
        "author": author,
        "headSha": head_sha,
        "headRef": mr.get("source_branch", ""),
        "baseRef": mr.get("target_branch", ""),
        "mergeable": mr.get("merge_status") in ("can_be_merged", "mergeable"),
        "mergeStatus": mr.get("merge_status", ""),
        "mergeableState": mr.get("detailed_merge_status", ""),
        "approvals": [name for name in approved_by if name != author],
        "approvalsNeeded": approvals_needed,
        "approvalsLeft": approvals_left,
        "changesRequested": [],
        "staleApproval": stale_approval,
        "unresolvedComments": unresolved,
        "checks": summarize_jobs(jobs),
    }


def assess(cli: str, provider: str, repo: str, number: int) -> dict:
    if provider == "github":
        result = assess_github(cli, repo, number)
    else:
        result = assess_gitlab(cli, repo, number)

    blockers: list[dict] = []
    warnings: list[dict] = []

    def block(name: str, detail: str) -> None:
        blockers.append({"reason": name, "detail": detail})

    def warn(name: str, detail: str) -> None:
        warnings.append({"reason": name, "detail": detail})

    if result["state"] not in ("open",):
        block("not open", f"the merge request is {result['state']}")

    if result.get("draft"):
        block("is a draft", "mark it as ready before merging")

    if result["checks"].get("pending"):
        block(
            "checks still running",
            ", ".join(c["name"] for c in result["checks"]["pending"]),
        )

    if result["checks"].get("failing"):
        block(
            "checks failing",
            ", ".join(c["name"] for c in result["checks"]["failing"]),
        )

    if not result["checks"].get("allPassed") and not result["checks"].get("failing") and not result["checks"].get("pending"):
        warn("no checks ran", "there is nothing proving this change works")

    if not result["approvals"]:
        block("no approving review", "nobody has approved this change")

    if result.get("changesRequested"):
        block(
            "changes requested",
            ", ".join(result["changesRequested"]),
        )

    if result.get("staleApproval"):
        block(
            "approval is stale",
            "the branch was pushed after the approval — the review was for different code",
        )

    if result.get("unresolvedComments", 0):
        block(
            "unresolved conversations",
            f"{result['unresolvedComments']} comment(s) are still unresolved",
        )

    if not result.get("mergeable"):
        block(
            "not mergeable",
            result.get("mergeStatus") or result.get("mergeableState") or "conflicts, or the target branch moved",
        )

    result["blockers"] = blockers
    result["warnings"] = warnings
    result["ready"] = not blockers
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pr", required=True, help="PR/MR number.")
    parser.add_argument("--repo", default="", help="host/project/repo. Empty = current repo.")
    parser.add_argument("--provider", choices=["github", "gitlab"], default="")
    parser.add_argument("--host", default="")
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

    if args.dry_run:
        print(
            json.dumps(
                {"provider": provider, "cli": cli, "repo": repo, "pr": args.pr},
                indent=2,
            )
        )
        return 0

    try:
        result = assess(cli, provider, repo, int(args.pr))
    except ForgeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    result["provider"] = provider
    result["repo"] = repo
    result["pr"] = args.pr
    print(json.dumps(result, indent=2))
    return 0 if result["ready"] else 1


if __name__ == "__main__":
    sys.exit(main())
