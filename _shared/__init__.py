"""Shared modules for the skills in this repository.

Importing this package puts the repository root on ``sys.path`` so that
``from _shared.forge import ...`` works from any script, no matter which
directory it was launched from.
"""

from __future__ import annotations

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
