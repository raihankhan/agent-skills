#!/usr/bin/env python3
"""Verify that a release was published, and that its tag points where it should.

A publish command that exits zero is not proof that the release is there.
This reads the release back off the forge and checks it against what was
intended: the tag exists, the tag points at the commit that was released,
the release has notes, and — for a tag pushed to the remote — the remote
has it too.

Exit codes:
  0  the release is present and correct
  1  the release is missing, or does not match
  2  bad usage
"""

from __future__ import annotations

import argparse
import json
import os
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
    return result.returncode, (result.stdout or "").strip()


def github_release(cli: str, repo: str, tag: str) -> dict | None:
    code, out = api_call([cli, "api", f"repos/{repo}/releases/tags/{tag}"])
    if code != 0:
        return None
    return parse_json(out) or {}


def gitlab_release(cli: str, repo: str, tag: str) -> dict | None:
    project = gitlab_project_path(repo)
    code, out = api_call([cli, "api", f"projects/{project}/releases/{tag}"])
    if code != 0:
        return None
    return parse_json(out) or {}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True, help="The release tag to verify.")
    parser.add_argument(
        "--repo", default="", help="host/project/repo. Empty = the current repository."
    )
    parser.add_argument("--provider", choices=["github", "gitlab"], default="")
    parser.add_argument("--host", default="")
    parser.add_argument(
        "--expect-sha",
        default="",
        help="The commit the tag is expected to point at. Empty = skip the check.",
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

    if args.dry_run:
        print(
            json.dumps(
                {"provider": provider, "cli": cli, "repo": repo, "tag": args.tag},
                indent=2,
            )
        )
        return 0

    release = (
        github_release(cli, repo, args.tag)
        if provider == "github"
        else gitlab_release(cli, repo, args.tag)
    )

    checks: list[dict] = []

    def record(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"check": name, "ok": ok, "detail": detail})

    if release is None:
        record("release exists", False, f"no release found for {args.tag}")
        print(json.dumps({"tag": args.tag, "ok": False, "checks": checks}, indent=2))
        return 1

    record("release exists", True)

    notes = release.get("body") or release.get("description") or ""
    record("has release notes", bool(notes.strip()), f"{len(notes)} characters")

    draft = release.get("draft", False)
    record("is published, not a draft", not draft, f"draft={draft}")

    # The tag's commit, on the forge and locally. `rev-list` peels an
    # annotated tag to the commit it points at, which is what the remote
    # comparison needs too.
    local_tag_sha = ""
    code, out = git(["rev-list", "-n", "1", args.tag])
    if code == 0:
        local_tag_sha = out.strip()
    record("tag resolves locally", bool(local_tag_sha), local_tag_sha)

    remote_tag_sha = ""
    # The trailing `*` is needed to match the peeled `^{}` line as well as
    # the tag itself. For an annotated tag, ls-remote prints the tag
    # object and then the commit it points at; the commit is the one to
    # compare, because the tag object's own SHA is not the commit.
    code, out = git(["ls-remote", "origin", f"refs/tags/{args.tag}*"])
    if code == 0:
        for line in out.splitlines():
            parts = line.split()
            if len(parts) < 2:
                continue
            sha, ref = parts[0], parts[1]
            if ref == f"refs/tags/{args.tag}^{{}}":
                remote_tag_sha = sha
            elif ref == f"refs/tags/{args.tag}" and not remote_tag_sha:
                remote_tag_sha = sha
    record(
        "tag is on the remote",
        bool(remote_tag_sha),
        remote_tag_sha or "the remote has no such tag",
    )

    if args.expect_sha:
        record(
            "tag points at the expected commit",
            local_tag_sha.startswith(args.expect_sha),
            f"expected {args.expect_sha[:7]}, got {local_tag_sha[:7]}",
        )

    # The local tag and the remote tag must resolve to the same commit.
    # A tag pushed before a later commit would move, and the release
    # would point at something different from what was published.
    if local_tag_sha and remote_tag_sha:
        record(
            "local and remote tags agree",
            local_tag_sha == remote_tag_sha,
            f"local {local_tag_sha[:7]}, remote {remote_tag_sha[:7]}",
        )

    ok = all(check["ok"] for check in checks)
    result = {
        "tag": args.tag,
        "provider": provider,
        "repo": repo,
        "ok": ok,
        "checks": checks,
        "url": (
            release.get("html_url")
            or release.get("_links", {}).get("self", "")
            if isinstance(release, dict)
            else ""
        ),
    }
    print(json.dumps(result, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
