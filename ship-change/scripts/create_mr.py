#!/usr/bin/env python3
"""Create a merge request or pull request with the right CLI for the host.

The provider is decided by detect_host.py (or an explicit --provider/--host),
so the same command works on GitHub and GitLab.

Exit codes:
  0  the MR/PR was created; the URL is printed on stdout
  1  the CLI refused to create it (message on stderr)
  2  bad usage
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from detect_host import detect, run  # noqa: E402


def build_github_args(args, target: str) -> list[str]:
    cmd = [
        "gh",
        "pr",
        "create",
        "--title",
        args.title,
        "--body-file",
        args.body_file,
        "--base",
        target,
        "--head",
        args.source_branch,
    ]
    if args.repo:
        cmd += ["--repo", args.repo]
    if args.draft:
        cmd += ["--draft"]
    for label in args.labels:
        cmd += ["--label", label]
    for reviewer in args.reviewers:
        cmd += ["--reviewer", reviewer]
    if args.milestone:
        cmd += ["--milestone", args.milestone]
    return cmd


def build_gitlab_args(args, target: str) -> list[str]:
    cmd = [
        "glab",
        "mr",
        "create",
        "--title",
        args.title,
        "--description-file",
        args.body_file,
        "--source-branch",
        args.source_branch,
        "--target-branch",
        target,
    ]
    if args.repo:
        cmd += ["--repo", args.repo]
    if args.draft:
        cmd += ["--draft"]
    for label in args.labels:
        cmd += ["--label", label]
    for reviewer in args.reviewers:
        cmd += ["--reviewer", reviewer]
    if args.milestone:
        cmd += ["--milestone", args.milestone]
    if args.remove_source_branch:
        cmd += ["--remove-source-branch"]
    if args.squash:
        cmd += ["--squash-before-merge"]
    if args.signoff:
        cmd += ["--signoff"]
    if args.auto_merge:
        cmd += ["--auto-merge"]
    return cmd


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--title", required=True, help="MR/PR title.")
    parser.add_argument("--body-file", required=True, help="File holding the description.")
    parser.add_argument("--source-branch", required=True, help="Head branch.")
    parser.add_argument("--target-branch", default="", help="Base branch. Empty = detect.")
    parser.add_argument("--repo", default="", help="host/project/repo. Empty = current repo.")
    parser.add_argument("--provider", choices=["github", "gitlab"], default="")
    parser.add_argument("--host", default="")
    parser.add_argument("--draft", action="store_true")
    parser.add_argument("--auto-merge", action="store_true")
    parser.add_argument("--remove-source-branch", action="store_true")
    parser.add_argument("--squash", action="store_true")
    parser.add_argument("--signoff", action="store_true")
    parser.add_argument("--label", action="append", default=[], dest="labels")
    parser.add_argument("--reviewer", action="append", default=[], dest="reviewers")
    parser.add_argument("--milestone", default="")
    parser.add_argument("--dry-run", action="store_true", help="Print the command without running it.")
    args = parser.parse_args()

    if not os.path.isfile(args.body_file):
        print(f"body file not found: {args.body_file}", file=sys.stderr)
        return 2

    if args.provider and args.host:
        provider = args.provider
    else:
        host_info = detect(None, "origin") if not args.host else None
        if host_info is None:
            print("could not detect the host; pass --host and --provider", file=sys.stderr)
            return 2
        provider = args.provider or host_info["provider"]
        if provider == "unknown":
            print(host_info.get("error", "unknown host"), file=sys.stderr)
            return 2

    target = args.target_branch
    if not target:
        target = detect_base_branch()
        if not target:
            print("could not detect a target branch; pass --target-branch", file=sys.stderr)
            return 2

    if provider == "github":
        cmd = build_github_args(args, target)
    else:
        cmd = build_gitlab_args(args, target)

    if args.dry_run:
        print(json.dumps({"provider": provider, "target": target, "command": cmd}, indent=2))
        return 0

    result = subprocess.run(cmd, capture_output=True, text=True)
    output = (result.stdout or "") + (result.stderr or "")
    url = extract_url(output)

    if result.returncode != 0:
        print(output.strip() or "the CLI failed to create the merge request", file=sys.stderr)
        return 1

    print(json.dumps({"provider": provider, "url": url, "output": output.strip()}, indent=2))
    return 0 if url else 1


def extract_url(text: str) -> str:
    """Pull the first http(s) URL out of CLI output."""
    import re

    match = re.search(r"https?://\S+", text)
    if not match:
        return ""
    return match.group(0).rstrip(".,);")


def detect_base_branch() -> str:
    """Resolve the base branch from the remote: develop > main > master."""
    for candidate in ("develop", "main", "master"):
        code = subprocess.run(
            ["git", "show-ref", "--verify", "--quiet", f"refs/remotes/origin/{candidate}"],
            capture_output=True,
        ).returncode
        if code == 0:
            return candidate
    return ""


if __name__ == "__main__":
    sys.exit(main())
