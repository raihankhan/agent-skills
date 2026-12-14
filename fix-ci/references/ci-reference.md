# CI reference

The scripts behind the `fix-ci` skill. They print JSON on stdout and use
exit codes to signal outcome.

## `scripts/ci_status.py`

Reads the checks on a pull request or merge request, and optionally the
first error from each failing check.

### Flags

| Flag | Effect |
|---|---|
| `--pr N` | Required. PR/MR number |
| `--repo host/project/repo` | Empty = the current repository |
| `--provider github\|gitlab` | Override host detection |
| `--host HOST` | Force a host |
| `--include-logs` | Fetch each failing check's log and include its first error |
| `--dry-run` | Print the resolved target without calling the forge |

### Output

```json
{
  "status": "failing",
  "total": 7,
  "counts": {"passed": 5, "failed": 2},
  "failing": [
    {
      "name": "unit-tests",
      "state": "failed",
      "conclusion": "failure",
      "url": "https://github.com/owner/repo/actions/runs/1",
      "id": "1234",
      "workflow": "github-actions",
      "firstError": "--- FAIL: TestThing\n..."
    }
  ],
  "pending": [],
  "allPassed": false,
  "provider": "github",
  "repo": "owner/repo",
  "pr": 42,
  "checks": []
}
```

`status` is one of `passing`, `failing`, `running`, `no-checks`.

### How the first error is found

The log is scanned for the first line matching a known failure marker:
`##[error]`, `ERROR:`, `error:`, `--- FAIL:`, `AssertionError`, `panic:`,
`Traceback`, `FAIL`, `npm ERR!`, `SyntaxError`, and similar. Three lines
of leading context and forty lines of trailing context are returned.

If nothing matches, the last forty lines are returned instead — a bare
stack trace usually has no marker on it.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | The checks were read |
| 1 | The forge refused, or the provider could not be detected |

## `scripts/ci_classify.py`

Classifies a failure from its log.

### Flags

| Flag | Effect |
|---|---|
| `--log-file PATH` | The log to classify. `-` reads stdin |
| `--log-text TEXT` | The log itself, if short |
| `--json` | Print the full result as JSON |

### Output

```json
{
  "classification": "bug",
  "confidence": "high",
  "evidence": [
    {
      "class": "bug",
      "strength": "strong",
      "reason": "a test assertion failed in the changed code",
      "matched": "--- FAIL:",
      "pattern": "--- FAIL:"
    }
  ],
  "flakyMarkers": [],
  "conflictingClasses": [],
  "guidance": "Fix the code, verify locally, push, and re-watch the check.",
  "actionable": true,
  "logLength": 2048
}
```

### The classes

| Class | Meaning | Actionable |
|---|---|---|
| `bug` | The change broke something | yes |
| `flaky` | The test is unreliable | no — fix the nondeterminism, not the test |
| `environment` | The check cannot reach a dependency | no — check the base branch |
| `pipeline` | The CI configuration is wrong | yes |
| `security` | A scanner found vulnerabilities or secrets | yes — upgrade, do not suppress |
| `unknown` | Not enough signal | no |

### How the classification is decided

Each rule carries a strength. `strong` evidence is decisive on its own;
`weak` evidence only tilts the balance.

When strong rules of different classes all match, the log usually contains
a cascade — one failure producing many. The class whose evidence appears
**earliest** in the log wins, because the first failure is the cause and
the rest are consequences. The conflict is recorded in
`conflictingClasses` so the report can mention it.

Flaky markers — `failed N times out of M`, `passed on retry`,
`flakiness detected` — override everything except `environment`, because a
test that passed on retry is flaky whatever its error text says.

ANSI escape sequences are stripped before the log is read. GitLab traces
are wrapped in colour codes, and a pattern split across an escape sequence
will not match.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | The failure was classified |
| 1 | There was no log to classify |
| 2 | Bad usage |

## `scripts/ci_reproduce.py`

Creates or removes the isolated worktree used to reproduce a failure.

### Flags

| Flag | Effect |
|---|---|
| `--pr N` | Required. PR/MR number |
| `--repo host/project/repo` | Empty = the current repository |
| `--path PATH` | Where to create the worktree. Default: a temp directory |
| `--keep` | Refuse to replace an existing worktree at the path |
| `--remove` | Remove the worktree instead of creating it |
| `--dry-run` | Print the resolved target |

### Output

```json
{
  "worktree": "/tmp/fix-ci-owner-repo-42",
  "headSha": "abc123",
  "baseSha": "def456",
  "headRef": "feature/thing",
  "baseRef": "develop",
  "provider": "github",
  "repo": "owner/repo",
  "pr": 42,
  "commands": {
    "atHead": "cd /tmp/fix-ci-owner-repo-42 && <your failing command>",
    "atBase": "git -C /tmp/fix-ci-owner-repo-42 checkout --detach def456 && cd /tmp/fix-ci-owner-repo-42 && <your failing command>"
  }
}
```

The worktree is created detached — no branch is created or moved.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | The worktree was created, or removed |
| 1 | It could not be created, or the target already exists |
| 2 | Bad usage |

## `scripts/ci_watch.py`

Waits for the checks to finish and reports the real state.

### Flags

| Flag | Effect |
|---|---|
| `--pr N` | Required. PR/MR number |
| `--timeout SECONDS` | How long to wait. Default 1800 |
| `--interval SECONDS` | Seconds between polls. Default 30 |
| `--once` | Check once and exit instead of waiting |
| `--repo host/project/repo` | Empty = the current repository |

### Output

```json
{
  "status": "passing",
  "counts": {"passed": 7},
  "failing": [],
  "pending": [],
  "passed": [{"name": "unit-tests", "state": "passed"}],
  "allPassed": true,
  "provider": "github",
  "repo": "owner/repo",
  "pr": 42,
  "headSha": "abc123",
  "mergeableState": "clean"
}
```

`timedOut: true` is added when the timeout expired with checks still
pending.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Every check passed |
| 1 | A check failed, or the timeout expired |
| 2 | Bad usage |

## `scripts/ci_comment.py`

Posts a comment on the PR/MR.

### Flags

| Flag | Effect |
|---|---|
| `--pr N` | Required. PR/MR number |
| `--body TEXT` | The comment text |
| `--body-file PATH` | The comment text, from a file |
| `--repo host/project/repo` | Empty = the current repository |
| `--dry-run` | Print the comment without posting it |

### Exit codes

| Code | Meaning |
|---|---|
| 0 | The comment was posted; its URL is on stdout |
| 1 | The forge refused |
| 2 | Bad usage, or no body |

## Troubleshooting

### "could not determine the remote URL"

The current directory is not a git repository with a remote, or the remote
is not called `origin`. Run the script with `--repo` pointing at a
checkout, or `--host` and `--provider` explicitly.

### The checks list is empty on GitLab

The MR has no pipeline yet, or the pipeline belongs to a different branch.
`glab ci status` in the checkout shows the same thing.

### "gh is not authenticated"

Run `gh auth login`. The scripts refuse to continue without a working CLI
— a half-applied fix with no way to push it is worse than no fix.

### The classification says `unknown`

The log did not contain a recognisable failure marker. Read the log
yourself. `unknown` means the script could not decide, not that the
failure is mysterious.

### The classification says `flaky` but the test fails every time

A test that fails on every run is not flaky, whatever the marker says.
Treat the marker as a hint, and check the evidence before acting.

### The fix reproduces locally but CI still fails

The difference is almost always environmental. Compare against the list in
SKILL.md Step 3 — versions, environment variables, timezone, parallelism,
network access.
