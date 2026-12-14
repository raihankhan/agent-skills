#!/usr/bin/env python3
"""Post a comment on a pull request or merge request.

Used by merge-pr to leave the closing note on the PR — what was merged,
which ticket it closes, and what happened to the branch.

Exit codes:
  0  the comment was posted; its URL is printed on stdout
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


def post_github(cli: str, repo: str, number: int, body: str) -> str:
    code, out = api_call(
        [
            cli,
            "api",
            "-X",
            "POST",
            f"repos/{repo}/issues/{number}/comments",
            "-f",
            f"body={body}",
        ]
    )
    if code != 0:
        raise ForgeError(out.strip() or "could not post the comment")
    data = parse_json(out) or {}
    return data.get("html_url", "") or extract_url(out)


def post_gitlab(cli: str, repo: str, number: int, body: str) -> str:
    project = gitlab_project_path(repo)
    code, out = api_call(
        [
            cli,
            "api",
            "-X",
            "POST",
            f"projects/{project}/merge_requests/{number}/notes",
            "-f",
            f"body={body}",
        ]
    )
    if code != 0:
        raise ForgeError(out.strip() or "could not post the comment")
    data = parse_json(out) or {}
    return data.get("web_url", "") or extract_url(out)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pr", required=True, help="PR/MR number.")
    parser.add_argument("--body", default="", help="Comment text.")
    parser.add_argument("--body-file", default="", help="File holding the comment text.")
    parser.add_argument("--repo", default="", help="host/project/repo. Empty = current repo.")
    parser.add_argument("--provider", choices=["github", "gitlab"], default="")
    parser.add_argument("--host", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if args.body_file:
        try:
            with open(args.body_file, encoding="utf-8") as handle:
                body = handle.read()
        except OSError as exc:
            print(f"could not read {args.body_file}: {exc}", file=sys.stderr)
            return 2
    else:
        body = args.body

    if not body.strip():
        print("no comment body", file=sys.stderr)
        return 2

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
                {"provider": provider, "repo": repo, "pr": number, "body": body},
                indent=2,
            )
        )
        return 0

    try:
        if provider == "github":
            url = post_github(cli, repo, number, body)
        else:
            url = post_gitlab(cli, repo, number, body)
    except ForgeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(json.dumps({"url": url, "provider": provider, "pr": number}, indent=2))
    return 0 if url else 1


if __name__ == "__main__":
    sys.exit(main())
