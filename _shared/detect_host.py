#!/usr/bin/env python3
"""Detect where a repository is hosted so the right CLI is used.

Resolution order:
  1. An explicit --remote / --host argument.
  2. The `origin` remote URL of the repository.
  3. The current working directory's git remote.

A GitHub host maps to `gh`, a GitLab host maps to `glab`. Self-hosted
GitLab (including SSH aliases that point at github.com/gitlab.com) is
resolved by asking the remote host itself.

Prints a JSON object on stdout:
  {"host": "gitlab.com", "provider": "gitlab", "cli": "glab", ...}
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

GITHUB_HOSTS = {
    "github.com",
    "www.github.com",
    "api.github.com",
}

GITLAB_HOSTS = {
    "gitlab.com",
    "www.gitlab.com",
}

# SSH scp-like syntax: git@host:path/to/repo.git
SCP_RE = re.compile(r"^(?:(?P<user>[^@/]+)@)?(?P<host>[^:/]+):(?P<path>.+)$")
# Standard URL syntax
URL_RE = re.compile(r"^(?P<scheme>[a-zA-Z][a-zA-Z0-9+.-]*)://(?:(?P<user>[^@/]+)@)?(?P<host>[^/:]+)(?::(?P<port>\d+))?/(?P<path>.*)$")


def run(cmd: list[str]) -> str:
    return run_full(cmd)[1].strip()


def run_full(cmd: list[str], env: dict | None = None) -> tuple[int, str]:
    """Run a command and return (exit code, stdout+stderr combined)."""
    full_env = dict(os.environ)
    if env:
        full_env.update(env)
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=30, env=full_env
        )
    except (OSError, subprocess.SubprocessError):
        return 1, ""
    return result.returncode, (result.stdout or "") + (result.stderr or "")


def parse_remote(url: str) -> dict:
    """Break a git remote URL into host and path."""
    if not url:
        return {}

    url = url.strip()

    match = URL_RE.match(url)
    if match:
        host = match.group("host").lower()
        path = match.group("path")
        # Strip a trailing .git
        path = re.sub(r"\.git$", "", path)
        return {"host": host, "path": path, "scheme": match.group("scheme")}

    match = SCP_RE.match(url)
    if match:
        host = match.group("host").lower()
        path = re.sub(r"\.git$", "", match.group("path"))
        return {"host": host, "path": path, "scheme": "ssh"}

    return {}


def resolve_ssh_alias(host: str) -> str:
    """Map an SSH alias (e.g. gitlab-devops) to its real host via ~/.ssh/config."""
    if host in GITHUB_HOSTS or host in GITLAB_HOSTS:
        return host

    ssh_config = os.path.expanduser("~/.ssh/config")
    if not os.path.isfile(ssh_config):
        return host

    try:
        with open(ssh_config, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return host

    in_block = False
    real_host = None
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("host "):
            patterns = line.split()[1:]
            in_block = host in patterns
            continue
        if in_block and line.lower().startswith("hostname "):
            real_host = line.split(None, 1)[1].strip()
            break
    return real_host.lower() if real_host else host


def classify(host: str) -> str:
    resolved = resolve_ssh_alias(host)
    if resolved in GITHUB_HOSTS:
        return "github"
    if resolved in GITLAB_HOSTS:
        return "gitlab"
    # Fall back on the literal host name for self-hosted installs.
    if "github" in resolved:
        return "github"
    if "gitlab" in resolved:
        return "gitlab"
    return "unknown"


def git_remote_url(repo: str | None, remote: str) -> str:
    cmd = ["git"]
    if repo:
        cmd += ["-C", repo]
    cmd += ["remote", "get-url", remote]
    return run(cmd)


def detect(repo: str | None, remote: str) -> dict:
    url = git_remote_url(repo, remote)
    parsed = parse_remote(url)

    result: dict = {
        "remoteUrl": url,
        "host": parsed.get("host"),
        "resolvedHost": None,
        "path": parsed.get("path"),
        "provider": "unknown",
        "cli": None,
        "cliAvailable": False,
        "cliAuthenticated": False,
        "authenticated": False,
    }

    if not parsed.get("host"):
        result["error"] = "could not determine the remote URL; is this a git repository with a remote?"
        return result

    resolved = resolve_ssh_alias(parsed["host"])
    result["resolvedHost"] = resolved

    provider = classify(parsed["host"])
    result["provider"] = provider

    if provider == "github":
        cli = "gh"
    elif provider == "gitlab":
        cli = "glab"
    else:
        result["error"] = (
            f"unrecognised host '{resolved}'. Set the provider explicitly or use "
            "a GitHub/GitLab remote."
        )
        return result

    result["cli"] = cli
    result["cliAvailable"] = bool(run(["which", cli]))
    result["cliAuthenticated"] = _check_auth(cli, resolved)
    result["authenticated"] = result["cliAvailable"] and result["cliAuthenticated"]
    return result


def _check_auth(cli: str, host: str) -> bool:
    """Check that the CLI is authenticated against the detected host.

    Both `gh auth status` and `glab auth status` write to stderr, so the
    streams have to be combined before matching.
    """
    if cli == "gh":
        code, out = run_full(["gh", "auth", "status"])
        if code != 0:
            return False
        # gh prints a line per host; look for our host or a default entry.
        if host in out:
            return True
        return "Logged in to github.com" in out
    if cli == "glab":
        code, out = run_full(["glab", "auth", "status"])
        if code == 0 and host in out:
            return True
        # glab may be authenticated to a different host; check with the override.
        code_env, out_env = run_full(["glab", "auth", "status"], env={"GITLAB_HOST": host})
        if code_env == 0:
            return True
        if out_env and "not logged" not in out_env.lower():
            return "Logged in to" in out_env
        return False
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", help="Repository path. Defaults to the current directory.")
    parser.add_argument("--remote", default="origin", help="Remote name. Defaults to origin.")
    parser.add_argument("--host", help="Force a host (skips remote inspection).")
    parser.add_argument(
        "--provider",
        choices=["github", "gitlab"],
        help="Force a provider when the host cannot be inferred.",
    )
    args = parser.parse_args()

    if args.provider and not args.host:
        print(
            json.dumps(
                {
                    "error": "--provider requires --host",
                    "provider": args.provider,
                },
                indent=2,
            )
        )
        return 2

    if args.host:
        provider = args.provider or classify(args.host)
        result = {
            "remoteUrl": "",
            "host": args.host,
            "resolvedHost": resolve_ssh_alias(args.host),
            "path": None,
            "provider": provider,
            "cli": "gh" if provider == "github" else "glab",
            "cliAvailable": bool(run(["which", "gh" if provider == "github" else "glab"])),
            "cliAuthenticated": False,
            "authenticated": False,
        }
        result["cliAuthenticated"] = _check_auth(result["cli"], result["resolvedHost"])
        result["authenticated"] = result["cliAvailable"] and result["cliAuthenticated"]
        print(json.dumps(result, indent=2))
        return 0 if provider != "unknown" else 1

    result = detect(args.repo, args.remote)
    print(json.dumps(result, indent=2))
    return 0 if result["provider"] != "unknown" else 1


if __name__ == "__main__":
    sys.exit(main())
