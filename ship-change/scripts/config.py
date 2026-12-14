#!/usr/bin/env python3
"""Load, resolve and persist the ship-change skill configuration.

The skill ships generic defaults in `defaults.json` next to this skill. The
user's own values live in a separate file outside the skill directory, so
nothing site-specific is ever published and the shipped defaults stay
read-only.

Resolution order, highest precedence first:
  1. `--set key.path=value`      ephemeral, this invocation only
  2. the user's config file      written by `--save`
  3. `defaults.json`             the shipped defaults

The user's config path is resolved at run time from whichever agent is
running, so the same skill works under Claude Code, Codex and Puku CLI:

  1. $CLAUDE_CONFIG_DIR/skills/ship-change/config.json
  2. $CODEX_HOME/skills/ship-change/config.json
  3. ~/.codex/skills/ship-change/config.json
  4. ~/.puku-cli/skills/ship-change/config.json
  5. ~/.claude/skills/ship-change/config.json
  6. ~/.config/ship-change/config.json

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
import tempfile
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX
    fcntl = None  # type: ignore[assignment]

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap  # noqa: E402

bootstrap.add_shared_to_path(os.path.dirname(os.path.abspath(__file__)))

from _shared.git_branch import detect_base_branch  # noqa: E402

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULTS_PATH = os.path.join(SKILL_DIR, "defaults.json")

SKILL_NAME = "ship-change"

# Keys that must resolve to a non-empty value before the workflow can run.
REQUIRED = [
    "jira.boardUrl",
    "jira.assigneeEmail",
    "git.targetBranch",
]

# Environment variables that identify the running agent's home directory.
AGENT_HOME_ENV_VARS = ("CLAUDE_CONFIG_DIR", "CODEX_HOME")

# Home directories of the agents that read skills from a fixed location.
# Ordered by how commonly they are the one in use; an explicit environment
# variable overrides all of them.
AGENT_HOME_DIRS = (
    os.path.join("~", ".claude"),
    os.path.join("~", ".codex"),
    os.path.join("~", ".puku-cli"),
)

# Fallback locations, used when none of the above exist.
USER_CONFIG_FALLBACKS = (
    os.path.join("~", ".claude", "skills", SKILL_NAME, "config.json"),
    os.path.join("~", ".config", SKILL_NAME, "config.json"),
)


# --------------------------------------------------------------------------
# value coercion and dotted paths
# --------------------------------------------------------------------------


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


def _unset_path(target: dict, dotted: str) -> bool:
    """Remove a dotted key. Returns True if something was removed."""
    parts = dotted.split(".")
    node: Any = target
    for part in parts[:-1]:
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    if isinstance(node, dict) and parts[-1] in node:
        del node[parts[-1]]
        return True
    return False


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


def deep_merge(base: dict, override: dict) -> dict:
    """Recursively merge `override` onto `base`. Override values win."""
    result = dict(base)
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


# --------------------------------------------------------------------------
# paths
# --------------------------------------------------------------------------


def resolve_user_config_path() -> str:
    """Find where the user's saved configuration lives.

    An explicitly configured agent home always wins — that is the agent's own
    override and it is unambiguous. Otherwise the first agent home that exists
    on disk is used, so each CLI reads the config it was installed for.
    """
    for env_var in AGENT_HOME_ENV_VARS:
        home = os.environ.get(env_var)
        if home:
            return os.path.join(
                os.path.expanduser(home), "skills", SKILL_NAME, "config.json"
            )

    for home in AGENT_HOME_DIRS:
        expanded = os.path.expanduser(home)
        if os.path.isdir(expanded):
            return os.path.join(expanded, "skills", SKILL_NAME, "config.json")

    return os.path.expanduser(USER_CONFIG_FALLBACKS[0])


def load_json_file(path: str) -> dict:
    """Read a JSON object from disk. Raises OSError / ValueError."""
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"expected a JSON object in {path}")
    return data


# --------------------------------------------------------------------------
# persistence
# --------------------------------------------------------------------------


def atomic_write_json(path: str, data: dict) -> None:
    """Write JSON to `path` atomically, readable only by the owner."""
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)

    handle, temp_path = tempfile.mkstemp(dir=directory, prefix=".ship-change-", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2)
            stream.write("\n")
        os.chmod(temp_path, 0o600)
        os.replace(temp_path, path)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def _lock(path: str):
    """Take an exclusive lock on a sibling lock file, if locking is available."""
    if fcntl is None:
        return None
    lock_path = os.path.join(os.path.dirname(path), ".ship-change.lock")
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    lock_file = open(lock_path, "w", encoding="utf-8")
    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
    return lock_file


def save_user_config(assignments: list[str], unset: list[str] | None = None) -> dict:
    """Merge assignments into the user's config file and write it back.

    Unrelated keys already in the file are preserved. The shipped defaults
    are never touched.
    """
    path = resolve_user_config_path()
    lock = _lock(path)
    try:
        existing: dict = {}
        if os.path.isfile(path):
            try:
                existing = load_json_file(path)
            except (OSError, ValueError) as exc:
                print(
                    f"could not read the user config at {path}: {exc}. "
                    "Remove it or fix it, then try again.",
                    file=sys.stderr,
                )
                raise SystemExit(2)

        for key, value in assignments:
            _set_path(existing, key, value)
        for key in unset or []:
            _unset_path(existing, key)

        atomic_write_json(path, existing)
        return existing
    finally:
        if lock is not None:
            lock.close()


def reset_user_config() -> bool:
    """Delete the user's config file. Returns True if a file was removed."""
    path = resolve_user_config_path()
    if os.path.isfile(path):
        os.unlink(path)
        return True
    return False


# --------------------------------------------------------------------------
# resolution
# --------------------------------------------------------------------------


def parse_board_url(url: str) -> dict:
    """Extract project key and board id from a Jira board URL.

    Handles both shapes:
      .../jira/software/projects/AB/boards/1234
      .../jira/software/board/1234
      .../jira/software/projects/AB/boards/1234/...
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


def derive_jira_keys(config: dict) -> dict:
    """Fill in site / projectKey / boardId from the configured board URL.

    A board URL is authoritative for the project it belongs to, so the derived
    values overwrite whatever was stored.
    """
    board_url = _get_path(config, "jira.boardUrl")
    if not board_url:
        return config

    derived = parse_board_url(board_url)
    jira = config.setdefault("jira", {})
    if derived["projectKey"]:
        jira["projectKey"] = derived["projectKey"]
    if derived["boardId"]:
        jira["boardId"] = derived["boardId"]
    if derived["site"]:
        jira["site"] = derived["site"]
    return config


def resolve_config(overrides: list[str]) -> dict:
    """Build the effective configuration."""
    try:
        defaults = load_json_file(DEFAULTS_PATH)
    except FileNotFoundError:
        print(f"defaults file not found: {DEFAULTS_PATH}", file=sys.stderr)
        raise SystemExit(2)
    except (OSError, ValueError) as exc:
        print(f"could not read {DEFAULTS_PATH}: {exc}", file=sys.stderr)
        raise SystemExit(2)

    user_path = resolve_user_config_path()
    user: dict = {}
    if os.path.isfile(user_path):
        try:
            user = load_json_file(user_path)
        except (OSError, ValueError) as exc:
            print(
                f"could not read the user config at {user_path}: {exc}. "
                f"Run `config.py --reset` to start over.",
                file=sys.stderr,
            )
            raise SystemExit(2)

    config = deep_merge(defaults, user)

    for override in overrides:
        key, _, raw_value = override.partition("=")
        _set_path(config, key.strip(), _coerce(raw_value))

    config = derive_jira_keys(config)

    # A missing target branch is filled in from the remote so the agent can
    # offer it to the user as a default.
    if not _get_path(config, "git.targetBranch"):
        detected = detect_base_branch()
        if detected:
            _set_path(config, "git.detectedBaseBranch", detected)

    return config


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="KEY.PATH=VALUE",
        help="Override a config value for this invocation only. Repeatable.",
    )
    parser.add_argument(
        "--save",
        action="append",
        default=[],
        metavar="KEY.PATH=VALUE",
        help="Persist a value into the user's config file. Repeatable.",
    )
    parser.add_argument(
        "--unset",
        action="append",
        default=[],
        metavar="KEY.PATH",
        help="Remove a key from the user's config file. Repeatable.",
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
    parser.add_argument(
        "--detect-branch",
        action="store_true",
        help="Print the base branch detected from the git remote and exit.",
    )
    parser.add_argument(
        "--user-config",
        action="store_true",
        help="Print the path of the user's config file and exit.",
    )
    parser.add_argument(
        "--show-paths",
        action="store_true",
        help="Print the defaults path and the user config path and exit.",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Delete the user's config file and exit.",
    )
    args = parser.parse_args()

    user_path = resolve_user_config_path()

    if args.user_config:
        print(user_path)
        return 0

    if args.show_paths:
        print(
            json.dumps(
                {
                    "defaultsPath": DEFAULTS_PATH,
                    "userConfigPath": user_path,
                    "userConfigExists": os.path.isfile(user_path),
                },
                indent=2,
            )
        )
        return 0

    if args.detect_branch:
        detected = detect_base_branch()
        print(detected)
        return 0 if detected else 1

    if args.reset:
        removed = reset_user_config()
        print(
            json.dumps(
                {"removed": removed, "userConfigPath": user_path},
                indent=2,
            )
        )
        return 0

    if args.save or args.unset:
        assignments = []
        for override in args.save:
            if "=" not in override:
                print(
                    f"invalid --save value (expected KEY.PATH=VALUE): {override}",
                    file=sys.stderr,
                )
                return 2
            key, _, raw_value = override.partition("=")
            assignments.append((key.strip(), _coerce(raw_value)))

        for key in args.unset:
            if "=" in key:
                print(
                    f"invalid --unset value (expected KEY.PATH): {key}",
                    file=sys.stderr,
                )
                return 2

        saved = save_user_config(assignments, args.unset)
        print(
            json.dumps(
                {
                    "saved": [key for key, _ in assignments],
                    "unset": args.unset,
                    "userConfigPath": user_path,
                    "config": _strip_comments(saved),
                },
                indent=2,
            )
        )
        return 0

    config = resolve_config(args.set)

    if args.board_url:
        config.setdefault("jira", {})["boardUrl"] = args.board_url
        config = derive_jira_keys(config)

    missing = [key for key in REQUIRED if not _get_path(config, key)]
    config = _strip_comments(config)
    config["_missing"] = missing
    config["_configPath"] = DEFAULTS_PATH
    config["_userConfigPath"] = user_path
    config["_userConfigExists"] = os.path.isfile(user_path)

    if args.print_missing_only:
        print(json.dumps({"missing": missing, "configPath": DEFAULTS_PATH}, indent=2))
        return 1 if missing else 0

    print(json.dumps(config, indent=2))
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
