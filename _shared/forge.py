#!/usr/bin/env python3
"""Shared helpers for talking to a forge (GitHub or GitLab) from a skill.

Every skill that touches a pull request or merge request needs the same
things: deciding which CLI to use, running it safely, retrying on rate
limits, and reading structured JSON back out. This module holds that, so
each skill's own scripts stay small and focused.

The provider is always decided by the remote, never guessed from a flag the
user forgot — `detect_host.detect()` resolves it, and `resolve_provider()`
raises rather than falling back to a default.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from urllib.parse import quote

# The shared modules live in <repo>/_shared. Each skill's scripts/ directory
# adds this to sys.path and imports from here.
_SHARED_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_SHARED_DIR)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from _shared.detect_host import detect  # noqa: E402
from _shared.detect_host import classify, resolve_ssh_alias, run_full  # noqa: E402


class ForgeError(RuntimeError):
    """Raised when the forge cannot be used as requested."""


def resolve_provider(
    repo: str | None = None,
    remote: str = "origin",
    provider: str = "",
    host: str = "",
) -> dict:
    """Work out which forge we are talking to and whether we can use it.

    Returns the detection dict from `detect_host.detect()`. Raises
    `ForgeError` when the provider is unknown or its CLI is missing or
    unauthenticated — a half-finished merge request is worse than none, so
    the caller is expected to stop rather than continue.
    """
    if provider and not host:
        raise ForgeError("--provider requires --host")

    if host:
        # Reuse detect_host's own classification so a forced host behaves
        # exactly like a detected one.
        resolved = provider or classify(host)
        cli = "gh" if resolved == "github" else "glab"
        info = {
            "remoteUrl": "",
            "host": host,
            "resolvedHost": resolve_ssh_alias(host),
            "path": None,
            "provider": resolved,
            "cli": cli,
            "cliAvailable": bool(run_full(["which", cli])[1].strip()),
            "cliAuthenticated": False,
            "authenticated": False,
        }
        info["cliAuthenticated"] = detect_host_auth(cli, info["resolvedHost"])
        info["authenticated"] = info["cliAvailable"] and info["cliAuthenticated"]
        if info.get("provider") == "unknown":
            raise ForgeError(
                info.get("error", f"unrecognised host '{host}'")
            )
        return info

    info = detect(repo, remote)
    if info.get("provider") == "unknown":
        raise ForgeError(
            info.get("error", "could not detect the forge from the git remote")
        )
    if not info.get("cliAvailable"):
        raise ForgeError(
            f"{info['cli']} is not installed — it is needed for {info['provider']}"
        )
    if not info.get("cliAuthenticated"):
        raise ForgeError(
            f"{info['cli']} is not authenticated against {info['resolvedHost']} — "
            f"run `{info['cli']} auth login` first"
        )
    return info


def detect_host_auth(cli: str, host: str) -> bool:
    """Check CLI auth against a specific host.

    Both `gh auth status` and `glab auth status` write to stderr, so the
    streams have to be combined before matching.
    """
    from _shared.detect_host import run_full

    if cli == "gh":
        code, out = run_full(["gh", "auth", "status"])
        if code != 0:
            return False
        if host and host in out:
            return True
        return "Logged in to github.com" in out
    if cli == "glab":
        code, out = run_full(["glab", "auth", "status"])
        if code == 0 and host and host in out:
            return True
        code_env, out_env = run_full(
            ["glab", "auth", "status"], env={"GITLAB_HOST": host}
        )
        if code_env == 0:
            return True
        if out_env and "not logged" not in out_env.lower():
            return "Logged in to" in out_env
        return False
    return False


def run(
    cmd: list[str],
    env: dict | None = None,
    timeout: int = 120,
    check: bool = False,
) -> tuple[int, str]:
    """Run a command and return (exit code, stdout+stderr combined).

    Every argument is coerced to a string — values read out of JSON can be
    ints, and subprocess rejects those.
    """
    cmd = [str(part) for part in cmd]
    full_env = dict(os.environ)
    if env:
        full_env.update(env)
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, env=full_env
        )
    except (OSError, subprocess.SubprocessError) as exc:
        if check:
            raise ForgeError(f"{' '.join(cmd[:3])} failed: {exc}") from exc
        return 1, str(exc)
    out = (result.stdout or "") + (result.stderr or "")
    if check and result.returncode != 0:
        raise ForgeError(out.strip() or f"{cmd[0]} exited {result.returncode}")
    return result.returncode, out


def api_call(
    cmd: list[str],
    env: dict | None = None,
    timeout: int = 120,
    retries: int = 4,
    backoff: float = 2.0,
) -> tuple[int, str]:
    """Run a forge command, retrying on rate limits.

    GitHub answers 429 when the token is over its budget; GitLab does the
    same. The retry is the difference between a loop that works and one
    that dies halfway through, so every forge mutation goes through here.
    """
    delay = backoff
    last = (1, "")
    for attempt in range(retries + 1):
        code, out = run(cmd, env=env, timeout=timeout)
        if code == 0:
            return code, out
        last = (code, out)
        lowered = out.lower()
        rate_limited = (
            "429" in out
            or "rate limit" in lowered
            or "too many requests" in lowered
            or "retry after" in lowered
        )
        if not rate_limited or attempt == retries:
            break
        time.sleep(delay)
        delay *= 2
    return last


def parse_json(text: str) -> dict | list | None:
    """Parse CLI output as JSON, tolerating leading noise.

    Some CLI commands print a warning before the payload. This looks for
    the first { or [ and parses from there.
    """
    text = (text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    for opener, closer in (("{", "}"), ("[", "]")):
        start = text.find(opener)
        end = text.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                continue
    return None


def json_field(data: object, *path: str, default: object = None) -> object:
    """Read a nested field out of parsed JSON, returning `default` if absent."""
    node: object = data
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return default
        node = node[key]
    return node


def extract_url(text: str) -> str:
    """Pull the first http(s) URL out of CLI output."""
    match = re.search(r"https?://\S+", text or "")
    return match.group(0).rstrip(".,);") if match else ""


def repo_slug(info: dict) -> str:
    """Return the repository slug for a detection result.

    GitHub's API takes `owner/repo`; GitLab's takes `group/subgroup/project`.
    Neither wants the host, so the host is stripped. The host is still
    available separately as `info["resolvedHost"]` for commands that need
    it (`--repo host/project/repo`).
    """
    return info.get("path") or ""


def repo_slug_with_host(info: dict) -> str:
    """Return the `host/project/repo` slug, as `--repo` expects it."""
    host = info.get("resolvedHost") or info.get("host") or ""
    path = info.get("path") or ""
    if host and path:
        return f"{host}/{path}"
    return path


def gitlab_project_path(slug: str) -> str:
    """URL-encode a GitLab project path for use in an API URL.

    GitLab's API addresses a project as `projects/<url-encoded-path>`. A
    path with subgroups — `group/subgroup/project` — has to have its
    slashes encoded, or the API treats them as path separators and
    answers 404.
    """
    return quote(slug, safe="")
