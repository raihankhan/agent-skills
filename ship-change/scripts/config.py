#!/usr/bin/env python3
"""Load and resolve the ship-change skill configuration.

Reads config.json from the skill directory and resolves values against
per-invocation overrides passed as --set key.path=value.

Exit codes:
  0  config resolved, JSON printed to stdout
  1  a required value is missing (the missing keys are listed on stderr
     under "missing:" so the agent knows exactly what to ask the user for)
  2  bad usage / unreadable config
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(SKILL_DIR, "config.json")

# Keys that must resolve to a non-empty value before the workflow can run.
REQUIRED = [
    "jira.boardUrl",
    "jira.assigneeEmail",
    "git.targetBranch",
]


def _coerce(value: str) -> Any:
    """Turn a --set value into the most natural JSON type."""
    lowered = value.strip().lower()
    if lowered in ("true", "false"):
        return lowered == "true"
    if lowered in ("null", "none", ""):
        return None
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        pass
    if value.strip().startswith(("[", "{")):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            pass
    return value


def _set_path(target: dict, dotted: str, value: Any) -> None:
    parts = dotted.split(".")
    node = target
    for part in parts[:-1]:
        if part not in node or not isinstance(node[part], dict):
            node[part] = {}
        node = node[part]
    node[parts[-1]] = value


def _get_path(source: dict, dotted: str) -> Any:
    node: Any = source
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def _strip_comments(raw: dict) -> dict:
    """Remove the $comment / $comment_* keys so they never leak downstream."""
    if isinstance(raw, dict):
        return {
            k: _strip_comments(v)
            for k, v in raw.items()
            if not (isinstance(k, str) and k.startswith("$comment"))
        }
    if isinstance(raw, list):
        return [_strip_comments(v) for v in raw]
    return raw


def parse_board_url(url: str) -> dict:
    """Extract project key and board id from a Jira board URL.

    Handles both shapes:
      .../jira/software/projects/PE/boards/2122
      .../jira/software/board/2122
      .../jira/software/projects/PE/boards/2122/...
    """
    result: dict[str, Any] = {"site": None, "projectKey": None, "boardId": None}
    if not url:
        return result

    stripped = url.strip().rstrip("/")
    if "://" in stripped:
        host_part = stripped.split("://", 1)[1]
        result["site"] = host_part.split("/", 1)[0]

    segments = [s for s in stripped.split("/") if s]
    for index, segment in enumerate(segments):
        if segment == "projects" and index + 1 < len(segments):
            result["projectKey"] = segments[index + 1]
        if segment == "boards" and index + 1 < len(segments):
            candidate = segments[index + 1]
            if candidate.isdigit():
                result["boardId"] = int(candidate)
        if segment == "board" and index + 1 < len(segments):
            candidate = segments[index + 1]
            if candidate.isdigit():
                result["boardId"] = int(candidate)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="KEY.PATH=VALUE",
        help="Override a config value. Repeatable.",
    )
    parser.add_argument(
        "--print-missing-only",
        action="store_true",
        help="Print only the missing required keys as JSON and exit.",
    )
    parser.add_argument(
        "--board-url",
        help="Convenience shortcut: set jira.boardUrl and derive project/board from it.",
    )
    args = parser.parse_args()

    if not os.path.isfile(CONFIG_PATH):
        print(f"config file not found: {CONFIG_PATH}", file=sys.stderr)
        return 2

    with open(CONFIG_PATH, encoding="utf-8") as handle:
        config = _strip_comments(json.load(handle))

    if args.board_url:
        config.setdefault("jira", {})["boardUrl"] = args.board_url

    for override in args.set:
        if "=" not in override:
            print(f"invalid --set value (expected KEY.PATH=VALUE): {override}", file=sys.stderr)
            return 2
        key, _, raw_value = override.partition("=")
        _set_path(config, key.strip(), _coerce(raw_value))

    # Derive project key / board id / site from the board URL when we have one.
    board_url = _get_path(config, "jira.boardUrl")
    if board_url:
        derived = parse_board_url(board_url)
        jira = config.setdefault("jira", {})
        if derived["projectKey"] and not jira.get("projectKey"):
            jira["projectKey"] = derived["projectKey"]
        if derived["boardId"] and not jira.get("boardId"):
            jira["boardId"] = derived["boardId"]
        if derived["site"] and not jira.get("site"):
            jira["site"] = derived["site"]
        # A board URL is authoritative for the project it belongs to.
        if derived["projectKey"]:
            jira["projectKey"] = derived["projectKey"]
        if derived["boardId"]:
            jira["boardId"] = derived["boardId"]
        if derived["site"]:
            jira["site"] = derived["site"]

    missing = [key for key in REQUIRED if not _get_path(config, key)]
    config["_missing"] = missing
    config["_configPath"] = CONFIG_PATH

    if args.print_missing_only:
        print(json.dumps({"missing": missing, "configPath": CONFIG_PATH}, indent=2))
        return 1 if missing else 0

    print(json.dumps(config, indent=2))
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
