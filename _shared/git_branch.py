#!/usr/bin/env python3
"""Resolve the base branch of a repository from its remote.

Shared by config.py (to offer the detected branch as a default) and
create_mr.py (to pick a target branch when none was given).

Prefers `develop`, then `main`, then `master`.
"""

from __future__ import annotations

import subprocess

CANDIDATES = ("develop", "main", "master")


def detect_base_branch(repo: str | None = None) -> str:
    """Return the first base branch that exists on the remote, or ""."""
    for candidate in CANDIDATES:
        cmd = ["git"]
        if repo:
            cmd += ["-C", repo]
        cmd += ["show-ref", "--verify", "--quiet", f"refs/remotes/origin/{candidate}"]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            continue
        if result.returncode == 0:
            return candidate
    return ""


if __name__ == "__main__":
    print(detect_base_branch())
