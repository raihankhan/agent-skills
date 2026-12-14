#!/usr/bin/env python3
"""Plan a release: read the state, compute the version, draft the changelog.

This is the read-only half of a release. Nothing is written, nothing is
tagged, nothing is published. It answers three questions:

  1. What version comes next?
  2. What changed since the last release?
  3. Is it safe to release from here?

The version is derived from the commits since the last tag, following
semantic versioning: a breaking change bumps the major, a new feature the
minor, a fix the patch. The convention used is the one
conventional-changelog and friends use — `feat:`, `fix:`, `BREAKING
CHANGE:` — because that is what most repositories' commit history already
looks like.

Exit codes:
  0  the plan is printed as JSON
  1  the repository state could not be read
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


def current_branch(repo: str | None) -> str:
    code, out = git(["rev-parse", "--abbrev-ref", "HEAD"], repo)
    return out if code == 0 else ""


def is_clean(repo: str | None) -> bool:
    code, out = git(["status", "--porcelain"], repo)
    return code == 0 and not out


def last_tag(repo: str | None) -> str:
    """The most recent tag, preferring one that looks like a version."""
    code, out = git(["tag", "--list", "--sort=-v:refname"], repo)
    if code != 0 or not out:
        return ""
    tags = [line.strip() for line in out.splitlines() if line.strip()]
    version_tags = [t for t in tags if re.match(r"^v?\d+\.\d+\.\d+", t)]
    return (version_tags or tags or [""])[0]


def parse_version(tag: str) -> tuple[int, int, int] | None:
    match = re.search(r"v?(\d+)\.(\d+)\.(\d+)", tag or "")
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def commits_since(tag: str, repo: str | None) -> list[dict]:
    """The commits since the last tag, parsed for type and scope."""
    if tag:
        code, out = git(["log", f"{tag}..HEAD", "--no-merges", "--pretty=format:%H%x1f%s%x1f%b%x1e"], repo)
    else:
        code, out = git(["log", "--no-merges", "--pretty=format:%H%x1f%s%x1f%b%x1e"], repo)
    if code != 0:
        return []

    commits = []
    for record in out.split("\x1e"):
        record = record.strip()
        if not record:
            continue
        parts = record.split("\x1f")
        sha = parts[0].strip()
        subject = parts[1].strip() if len(parts) > 1 else ""
        body = parts[2].strip() if len(parts) > 2 else ""
        parsed = parse_commit(subject, body)
        parsed["sha"] = sha
        parsed["subject"] = subject
        commits.append(parsed)
    return commits


def parse_commit(subject: str, body: str) -> dict:
    """Read the type, scope and breaking flag off a conventional commit."""
    result = {
        "type": "other",
        "scope": "",
        "breaking": False,
        "description": subject,
    }

    match = re.match(
        r"^(?P<type>[a-zA-Z]+)(?:\((?P<scope>[^)]*)\))?(?P<breaking>!)?:\s*(?P<desc>.+)$",
        subject,
    )
    if match:
        result["type"] = match.group("type").lower()
        result["scope"] = match.group("scope") or ""
        result["breaking"] = bool(match.group("breaking"))
        result["description"] = match.group("desc").strip()

    if "BREAKING CHANGE" in body or "BREAKING-CHANGE" in body:
        result["breaking"] = True

    return result


# Commit types that reach a changelog, and where they go.
CHANGELOG_SECTIONS = (
    ("breaking", "Breaking Changes"),
    ("feat", "Features"),
    ("fix", "Bug Fixes"),
    ("perf", "Performance"),
    ("refactor", "Refactoring"),
    ("docs", "Documentation"),
    ("test", "Tests"),
    ("build", "Build"),
    ("ci", "CI"),
    ("chore", "Chores"),
)

# Types that bump the version. A type outside this list is a chore and
# does not reach a release.
VERSION_BUMP_TYPES = ("feat", "fix", "perf", "refactor")


def version_format(previous_tag: str) -> tuple[str, str]:
    """Work out how this repository writes its version tags.

    A repository that tags `release-v0.26.0` should keep tagging
    `release-v0.27.0`, not switch to `v0.27.0` mid-stream. The prefix and
    the `v` are both taken from the previous tag.

    Returns (prefix, separator) where the tag is prefix + separator +
    major.minor.patch. The separator is "v" or "".
    """
    if not previous_tag:
        return "", "v"

    match = re.match(r"^(?P<prefix>.*?)(?P<v>v?)(?P<major>\d+)\.\d+\.\d+", previous_tag)
    if not match:
        return "", "v"

    prefix = match.group("prefix")
    separator = match.group("v")
    return prefix, separator or ""


def format_version(
    version: tuple[int, int, int], previous_tag: str = "", force: str = ""
) -> str:
    """Render a version tuple in the repository's own tag format."""
    if force:
        return force
    prefix, separator = version_format(previous_tag)
    major, minor, patch = version
    return f"{prefix}{separator}{major}.{minor}.{patch}"


def next_version(current: tuple[int, int, int] | None, commits: list[dict]) -> tuple[int, int, int]:
    """Compute the next version from the commits since the last tag."""
    if current is None:
        # The very first release. There is no version to increment, so it
        # starts at 0.1.0 — a repository's first tag is never 0.0.0.
        return (0, 1, 0)

    major, minor, patch = current

    if any(c["breaking"] for c in commits):
        return (major + 1, 0, 0)

    types = {c["type"] for c in commits}
    if "feat" in types:
        return (major, minor + 1, 0)
    if types & set(VERSION_BUMP_TYPES):
        return (major, minor, patch + 1)
    return (major, minor, patch)


def categorize(commits: list[dict], include_other: bool = True) -> dict:
    """Group the commits into changelog sections.

    Commits whose type is not recognised — a repository that does not use
    conventional commits — are collected under "Other Changes" rather than
    dropped. A changelog that silently omits half the commits is worse
    than an untidy one: it hides work that shipped.
    """
    sections: dict[str, list[dict]] = {}
    for commit in commits:
        if commit["breaking"]:
            key = "breaking"
        elif commit["type"] in {name for name, _ in CHANGELOG_SECTIONS}:
            key = commit["type"]
        elif include_other:
            key = "other"
        else:
            continue
        sections.setdefault(key, []).append(commit)

    ordered = []
    for key, title in CHANGELOG_SECTIONS:
        if key in sections:
            ordered.append({"title": title, "key": key, "commits": sections[key]})
    if "other" in sections:
        ordered.append(
            {"title": "Other Changes", "key": "other", "commits": sections["other"]}
        )
    return {"sections": ordered}


def render_changelog(version: str, previous: str, grouped: dict, date: str) -> str:
    """Render the changelog in the Keep a Changelog format."""
    lines = [f"## [{version}] - {date}"]
    if previous:
        lines.append("")
        lines.append(f"[Full changelog](compare/{previous}...{version})")
    lines.append("")

    for section in grouped["sections"]:
        lines.append(f"### {section['title']}")
        lines.append("")
        for commit in section["commits"]:
            scope = f"**{commit['scope']}:** " if commit["scope"] else ""
            lines.append(f"- {scope}{commit['description']} ({commit['sha'][:7]})")
        lines.append("")

    if not grouped["sections"]:
        lines.append("No changes recorded.")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo", default="", help="Repository path. Empty = the current directory."
    )
    parser.add_argument(
        "--tag",
        default="",
        help="The previous release tag. Empty = the most recent version tag.",
    )
    parser.add_argument(
        "--version",
        default="",
        help="Force a version instead of computing one.",
    )
    parser.add_argument(
        "--date", default="", help="Release date. Defaults to today, YYYY-MM-DD."
    )
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="Plan a release even with uncommitted changes.",
    )
    parser.add_argument(
        "--no-other",
        action="store_true",
        help="Leave out commits whose type is not a conventional-commit type.",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    repo = args.repo or None

    branch = current_branch(repo)
    clean = is_clean(repo)
    tag = args.tag or last_tag(repo)
    previous_version = parse_version(tag)

    if not clean and not args.allow_dirty:
        print(
            "the working tree has uncommitted changes — commit them, or pass "
            "--allow-dirty to plan a release anyway",
            file=sys.stderr,
        )
        return 1

    commits = commits_since(tag, repo)
    computed = next_version(previous_version, commits)
    version = format_version(computed, tag, args.version)

    date = args.date
    if not date:
        code, out = git(["log", "-1", "--format=%cd", "--date=short"], repo)
        date = out if code == 0 and out else "unknown"

    grouped = categorize(commits, include_other=not args.no_other)
    changelog = render_changelog(
        version, tag or "", grouped, date
    )

    plan = {
        "version": version,
        "previousTag": tag,
        "previousVersion": (
            f"{previous_version[0]}.{previous_version[1]}.{previous_version[2]}"
            if previous_version
            else ""
        ),
        "bumpType": (
            "major" if computed[0] != (previous_version or (0, 0, 0))[0]
            else "minor" if computed[1] != (previous_version or (0, 0, 0))[1]
            else "patch"
        ),
        "branch": branch,
        "clean": clean,
        "commitCount": len(commits),
        "commits": commits,
        "changelog": changelog,
        "sections": grouped["sections"],
        "date": date,
        "dryRun": args.dry_run,
        "tagFormat": {
            "prefix": version_format(tag)[0],
            "separator": version_format(tag)[1],
            "example": format_version(computed, tag),
        },
    }

    print(json.dumps(plan, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
