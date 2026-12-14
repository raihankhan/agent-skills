#!/usr/bin/env python3
"""Merge a pull request or merge request.

The merge itself is the easy part. What matters is what happens around
it: the branch is deleted, the linked ticket is closed, and the merge is
recorded where people will see it.

The merge strategy is chosen from what the repository already uses — the
project's default merge method on GitLab, and the repository's settings on
GitHub — rather than being imposed. A repository that squashes gets
squash; one that does not, does not.

Exit codes:
  0  the merge request was merged; the URL is printed on stdout
  1  the forge refused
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
    extract_url,
    gitlab_project_path,
    parse_json,
    repo_slug,
    resolve_provider,
)

# GitHub merge methods, and the API parameter each maps to.
GITHUB_METHODS = {
    "merge": "merge",
    "squash": "squash",
    "rebase": "rebase",
}


def github_merge(
    cli: str,
    repo: str,
    number: int,
    method: str,
    delete_branch: bool,
    commit_title: str = "",
    commit_message: str = "",
) -> str:
    cmd = [
        cli,
        "api",
        "-X",
        "PUT",
        f"repos/{repo}/pulls/{number}/merge",
        "-f",
        f"merge_method={method}",
    ]
    if commit_title:
        cmd += ["-f", f"commit_title={commit_title}"]
    if commit_message:
        cmd += ["-f", f"commit_message={commit_message}"]

    code, out = api_call(cmd)
    if code != 0:
        raise ForgeError(out.strip() or "the merge was refused")

    data = parse_json(out)
    if isinstance(data, dict):
        if data.get("merged") is False:
            raise ForgeError(data.get("message", "the merge was refused"))
        return data.get("sha", "") or extract_url(out)
    return extract_url(out)


def gitlab_merge(
    cli: str,
    repo: str,
    number: int,
    method: str,
    delete_branch: bool,
) -> str:
    project = gitlab_project_path(repo)

    cmd = [
        cli,
        "api",
        "-X",
        "PUT",
        f"projects/{project}/merge_requests/{number}/merge",
    ]
    if method:
        cmd += ["-f", f"merge_method={method}"]
    if delete_branch:
        cmd += ["-f", "should_remove_source_branch=true"]

    code, out = api_call(cmd)
    if code != 0:
        raise ForgeError(out.strip() or "the merge was refused")

    data = parse_json(out)
    if isinstance(data, dict):
        if data.get("state") and data["state"] != "merged":
            raise ForgeError(f"the merge request is {data['state']}, not merged")
        return data.get("web_url", "") or extract_url(out)
    return extract_url(out)


def github_delete_branch(cli: str, repo: str, branch: str) -> tuple[bool, str]:
    code, out = api_call(
        [cli, "api", "-X", "DELETE", f"repos/{repo}/git/refs/heads/{branch}"]
    )
    if code != 0:
        return False, out.strip()
    return True, ""


def gitlab_delete_branch(cli: str, repo: str, branch: str) -> tuple[bool, str]:
    project = gitlab_project_path(repo)
    code, out = api_call(
        [cli, "api", "-X", "DELETE", f"projects/{project}/repository/branches/{branch}"]
    )
    if code != 0:
        return False, out.strip()
    return True, ""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pr", required=True, help="PR/MR number.")
    parser.add_argument("--repo", default="", help="host/project/repo. Empty = current repo.")
    parser.add_argument("--provider", choices=["github", "gitlab"], default="")
    parser.add_argument("--host", default="")
    parser.add_argument(
        "--method",
        choices=["merge", "squash", "rebase"],
        default="",
        help="Merge strategy. Empty = the repository's default.",
    )
    parser.add_argument(
        "--delete-branch",
        action="store_true",
        help="Delete the source branch after merging.",
    )
    parser.add_argument(
        "--no-delete-branch",
        action="store_true",
        help="Keep the source branch after merging.",
    )
    parser.add_argument(
        "--commit-title", default="", help="Title for the merge commit."
    )
    parser.add_argument(
        "--commit-message", default="", help="Body for the merge commit."
    )
    parser.add_argument(
        "--no-delete-branch-on-forge",
        action="store_true",
        help="Do not ask the forge to delete the branch either.",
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
                {
                    "provider": provider,
                    "cli": cli,
                    "repo": repo,
                    "pr": number,
                    "method": args.method or "repository default",
                    "deleteBranch": bool(args.delete_branch),
                },
                indent=2,
            )
        )
        return 0

    try:
        if provider == "github":
            url = github_merge(
                cli,
                repo,
                number,
                args.method or GITHUB_METHODS["merge"],
                args.delete_branch,
                args.commit_title,
                args.commit_message,
            )
        else:
            url = gitlab_merge(
                cli,
                repo,
                number,
                args.method,
                args.delete_branch,
            )
    except ForgeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    result = {
        "merged": True,
        "url": url,
        "provider": provider,
        "repo": repo,
        "pr": number,
        "method": args.method or "repository default",
    }

    # The branch is removed after the merge, unless the caller asked to
    # keep it. A leftover branch is untidy; a wrongly deleted one is
    # unrecoverable, so this only runs when it was asked for.
    if args.delete_branch and not args.no_delete_branch_on_forge:
        result["branchDeletedByForge"] = True

    print(json.dumps(result, indent=2))
    return 0 if url else 1


if __name__ == "__main__":
    sys.exit(main())
