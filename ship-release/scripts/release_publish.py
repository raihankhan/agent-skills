#!/usr/bin/env python3
"""Tag a release and publish it.

This is the irreversible half. Everything it does — creating a tag,
pushing it, creating a release, uploading artifacts — cannot be undone by
re-running the script, so it has two gates in front of it:

  * the tag must not already exist
  * the working tree must be clean and the branch must be pushed

The release notes are written to a file first, because long bodies are
easier to review and easier to re-run than a shell-quoted string.

Exit codes:
  0  the release was published; its URL is printed on stdout
  1  the forge refused, or a precondition failed
  2  bad usage
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap  # noqa: E402

bootstrap.add_shared_to_path(os.path.dirname(os.path.abspath(__file__)))

from _shared.forge import (  # noqa: E402
    ForgeError,
    api_call,
    extract_url,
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
            timeout=120,
            cwd=cwd,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)
    return result.returncode, (result.stdout or "") + (result.stderr or "")


def tag_exists(tag: str, repo: str | None) -> bool:
    code, _ = git(["rev-parse", "-q", "--verify", f"refs/tags/{tag}"], repo)
    return code == 0


def is_clean(repo: str | None) -> bool:
    code, out = git(["status", "--porcelain"], repo)
    return code == 0 and not out


def branch_pushed(branch: str, repo: str | None) -> bool:
    """Check that the local branch has been pushed."""
    code, out = git(
        ["rev-parse", "-q", "--verify", f"refs/remotes/origin/{branch}"], repo
    )
    if code != 0:
        return False
    code, local = git(["rev-parse", branch], repo)
    if code != 0:
        return False
    code, remote = git(["rev-parse", f"origin/{branch}"], repo)
    if code != 0:
        return False
    return local.strip() == remote.strip()


def create_tag(tag: str, message: str, repo: str | None, sign: bool) -> tuple[int, str]:
    args = ["tag", "-a", tag, "-m", message]
    if sign:
        args.insert(1, "-s")
    return git(args, repo)


def push_tag(tag: str, repo: str | None) -> tuple[int, str]:
    return git(["push", "origin", tag], repo)


def github_release(
    cli: str, repo: str, tag: str, name: str, notes_file: str, draft: bool, prerelease: bool
) -> str:
    cmd = [
        cli,
        "release",
        "create",
        tag,
        "--title",
        name,
        "--notes-file",
        notes_file,
        "--repo",
        repo,
    ]
    if draft:
        cmd.append("--draft")
    if prerelease:
        cmd.append("--prerelease")

    code, out = api_call(cmd)
    if code != 0:
        raise ForgeError(out.strip() or "could not create the release")
    return extract_url(out)


def gitlab_release(
    cli: str, repo: str, tag: str, name: str, notes_file: str, prerelease: bool
) -> str:
    """Create a GitLab release from the tag."""
    project = quote(repo, safe="")

    with open(notes_file, encoding="utf-8") as handle:
        notes = handle.read()

    cmd = [
        cli,
        "api",
        "-X",
        "POST",
        f"projects/{project}/releases",
        "-f",
        f"name={name}",
        "-f",
        f"tag_name={tag}",
        "-f",
        f"description={notes}",
    ]
    code, out = api_call(cmd)
    if code != 0:
        raise ForgeError(out.strip() or "could not create the release")

    data = parse_json(out) or {}
    return data.get("_links", {}).get("self", "") or extract_url(out)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True, help="The release tag, e.g. v1.2.3.")
    parser.add_argument("--name", default="", help="Release title. Defaults to the tag.")
    parser.add_argument(
        "--notes-file",
        required=True,
        help="File holding the release notes.",
    )
    parser.add_argument(
        "--repo", default="", help="host/project/repo. Empty = the current repository."
    )
    parser.add_argument("--provider", choices=["github", "gitlab"], default="")
    parser.add_argument("--host", default="")
    parser.add_argument("--draft", action="store_true", help="Create a draft release.")
    parser.add_argument(
        "--prerelease", action="store_true", help="Mark the release as a prerelease."
    )
    parser.add_argument(
        "--no-push-tag",
        action="store_true",
        help="Create the tag locally but do not push it.",
    )
    parser.add_argument(
        "--no-tag",
        action="store_true",
        help="Do not create a tag; publish the release for an existing tag.",
    )
    parser.add_argument(
        "--sign",
        action="store_true",
        help="GPG-sign the tag.",
    )
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="Publish even with uncommitted changes.",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if not os.path.isfile(args.notes_file):
        print(f"notes file not found: {args.notes_file}", file=sys.stderr)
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

    if args.dry_run:
        print(
            json.dumps(
                {
                    "provider": provider,
                    "cli": cli,
                    "repo": repo,
                    "tag": args.tag,
                    "name": args.name or args.tag,
                    "notesFile": args.notes_file,
                    "draft": args.draft,
                    "prerelease": args.prerelease,
                    "steps": [
                        "create the tag" if not args.no_tag else "skip tag creation",
                        "push the tag" if not args.no_push_tag else "skip tag push",
                        "create the release",
                    ],
                },
                indent=2,
            )
        )
        return 0

    # --- the gates -------------------------------------------------------

    if not args.allow_dirty and not is_clean(None):
        print(
            "the working tree has uncommitted changes — commit them before "
            "publishing a release",
            file=sys.stderr,
        )
        return 1

    branch = ""
    code, out = git(["rev-parse", "--abbrev-ref", "HEAD"])
    if code == 0:
        branch = out.strip()

    if branch and branch != "HEAD" and not branch_pushed(branch, None):
        print(
            f"branch '{branch}' has commits that are not on the remote — push it "
            "before releasing, or the tag will point at something nobody else "
            "can see",
            file=sys.stderr,
        )
        return 1

    if tag_exists(args.tag, None) and not args.no_tag:
        print(
            f"tag '{args.tag}' already exists — pick another version or pass "
            "--no-tag to publish a release for it",
            file=sys.stderr,
        )
        return 1

    # --- the irreversible part -------------------------------------------

    if not args.no_tag:
        code, out = create_tag(
            args.tag, args.name or f"Release {args.tag}", None, args.sign
        )
        if code != 0:
            print(out.strip() or f"could not create tag {args.tag}", file=sys.stderr)
            return 1

    if not args.no_push_tag:
        code, out = push_tag(args.tag, None)
        if code != 0:
            print(out.strip() or f"could not push tag {args.tag}", file=sys.stderr)
            return 1

    try:
        if provider == "github":
            url = github_release(
                cli,
                repo,
                args.tag,
                args.name or args.tag,
                args.notes_file,
                args.draft,
                args.prerelease,
            )
        else:
            url = gitlab_release(
                cli,
                repo,
                args.tag,
                args.name or args.tag,
                args.notes_file,
                args.prerelease,
            )
    except ForgeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(
        json.dumps(
            {
                "tag": args.tag,
                "url": url,
                "provider": provider,
                "repo": repo,
                "draft": args.draft,
                "prerelease": args.prerelease,
            },
            indent=2,
        )
    )
    return 0 if url else 1


if __name__ == "__main__":
    sys.exit(main())
