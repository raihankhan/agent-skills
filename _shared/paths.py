#!/usr/bin/env python3
"""Locate the repository root and the shared modules.

Every script in every skill needs to import the shared library, which lives
at `<repo root>/_shared/`. The skill itself may be installed as a loose
directory (`~/.claude/skills/fix-ci/`) or as a plugin payload, so the root
is found by walking up from the script until a directory containing
`_shared/` appears.

Usage:

    import sys, os
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from _shared.paths import add_shared_to_path
    add_shared_to_path()
"""

from __future__ import annotations

import os
import sys

SHARED_DIRNAME = "_shared"


def find_repo_root(start: str | None = None) -> str:
    """Walk up from `start` looking for the directory that holds `_shared/`.

    Falls back to the parent of this file's directory, which is correct
    when the skill is installed as a loose directory with `_shared/`
    alongside it.
    """
    current = os.path.abspath(start or __file__)
    if os.path.isfile(current):
        current = os.path.dirname(current)

    probe = current
    for _ in range(6):
        if os.path.isdir(os.path.join(probe, SHARED_DIRNAME)):
            return probe
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent

    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def add_shared_to_path(start: str | None = None) -> str:
    """Put the repository root on sys.path so `_shared` is importable.

    This has to run before `import _shared.*`, which is why it lives in its
    own module rather than being imported from one.
    """
    root = find_repo_root(start)
    if root not in sys.path:
        sys.path.insert(0, root)
    return root


# Make the repository root importable as soon as this module is loaded, so
# `from _shared.paths import add_shared_to_path` works even when the caller
# has not put the root on sys.path yet.
add_shared_to_path()
