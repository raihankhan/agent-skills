#!/usr/bin/env python3
"""Put the repository root on sys.path so `_shared` is importable.

Each skill's scripts/ directory contains a copy of this file, so a script
can do:

    import bootstrap  # noqa: F401
    from _shared.forge import resolve_provider

The root is found by walking up from the script until a directory
containing `_shared/` appears. That works whether the skill is installed
as a loose directory or read from a plugin payload.
"""

from __future__ import annotations

import os
import sys


def _find_root(start: str) -> str:
    probe = start
    for _ in range(6):
        if os.path.isdir(os.path.join(probe, "_shared")):
            return probe
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def add_shared_to_path(start: str | None = None) -> str:
    """Put the repository root on sys.path and return it."""
    if start is None:
        start = os.path.dirname(os.path.abspath(__file__))
    root = _find_root(os.path.abspath(start))
    if root not in sys.path:
        sys.path.insert(0, root)
    return root
