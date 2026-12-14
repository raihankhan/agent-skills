# Release reference

The scripts behind the `ship-release` skill. They print JSON on stdout and
use exit codes to signal outcome.

## `scripts/release_plan.py`

Computes the next version and drafts the changelog. Read-only — it writes
nothing, tags nothing, publishes nothing.

### Flags

| Flag | Effect |
|---|---|
| `--repo PATH` | Repository to plan for. Default: the current directory |
| `--tag TAG` | The previous release tag. Default: the most recent version tag |
| `--version V` | Force a version instead of computing one |
| `--date DATE` | Release date. Default: the last commit's date |
| `--no-other` | Leave out commits that are not conventional commits |
| `--allow-dirty` | Plan even with uncommitted changes |
| `--dry-run` | Reserved; the plan is always read-only |

### Output

```json
{
  "version": "release-v0.27.0",
  "previousTag": "release-v0.26.0",
  "previousVersion": "0.26.0",
  "bumpType": "minor",
  "branch": "main",
  "clean": true,
  "commitCount": 14,
  "commits": [
    {"type": "feat", "scope": "auth", "breaking": false, "description": "add SSO", "sha": "abc123"}
  ],
  "changelog": "## [release-v0.27.0] - 2026-12-14\n\n### Features\n\n- **auth:** add SSO (abc123)\n",
  "sections": [
    {"title": "Features", "key": "feat", "commits": []}
  ],
  "date": "2026-12-14",
  "tagFormat": {"prefix": "release-", "separator": "v", "example": "release-v0.27.0"}
}
```

### How the version is computed

The commits since the last tag are classified by their conventional-commit
prefix:

| Condition | Bump |
|---|---|
| Any commit has a `BREAKING CHANGE:` footer, or a `!` after the type | major |
| Any commit is `feat:` | minor |
| Any commit is `fix:`, `perf:` or `refactor:` | patch |
| Only `chore:`, `docs:`, `test:` and similar | patch, no change |
| No previous tag exists | `0.1.0` |

The tag format follows the repository's own. A repo that tags
`release-v0.26.0` gets `release-v0.27.0` — the prefix and the `v` are
taken from the previous tag, so the format never changes mid-stream.

### The changelog sections

`Breaking Changes`, `Features`, `Bug Fixes`, `Performance`,
`Refactoring`, `Documentation`, `Tests`, `Build`, `CI`, `Chores`, and
`Other Changes`.

Commits whose type is not recognised land in `Other Changes` rather than
being dropped — a changelog that silently omits half the commits hides
work that shipped. Use `--no-other` to leave them out.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | The plan was produced |
| 1 | The working tree is dirty and `--allow-dirty` was not passed |
| 2 | Bad usage |

## `scripts/release_publish.py`

Creates the tag, pushes it, and publishes the release. This is the
irreversible half.

### Flags

| Flag | Effect |
|---|---|
| `--tag TAG` | Required. The release tag |
| `--name NAME` | Release title. Defaults to the tag |
| `--notes-file PATH` | Required. The release notes |
| `--repo host/project/repo` | Empty = the current repository |
| `--provider github\|gitlab` | Override host detection |
| `--host HOST` | Force a host |
| `--draft` | Create a draft release |
| `--prerelease` | Mark the release as a prerelease |
| `--no-tag` | Do not create a tag; publish for an existing one |
| `--no-push-tag` | Create the tag locally but do not push it |
| `--sign` | GPG-sign the tag |
| `--allow-dirty` | Publish even with uncommitted changes |
| `--dry-run` | Print the steps without running them |

### The gates

| Gate | Why |
|---|---|
| The working tree must be clean | A release from a dirty tree is unreproducible |
| The branch must be pushed | Otherwise the tag points at commits nobody else has |
| The tag must not already exist | A second tag on the same commit is a mistake, not a retry |

A failed gate stops the script with a message saying why. Fix the cause
rather than passing `--allow-dirty` to get past it.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | The release was published; its URL is on stdout |
| 1 | A gate failed, or the forge refused |
| 2 | Bad usage, or the notes file is missing |

## `scripts/release_verify.py`

Reads the release back off the forge and checks it against what was
intended.

### Flags

| Flag | Effect |
|---|---|
| `--tag TAG` | Required. The release tag to verify |
| `--repo host/project/repo` | Empty = the current repository |
| `--expect-sha SHA` | The commit the tag is expected to point at |
| `--dry-run` | Print the resolved target |

### The checks

| Check | What it means |
|---|---|
| `release exists` | The forge has a release for the tag |
| `has release notes` | The release has a non-empty body |
| `is published, not a draft` | The release is not a draft |
| `tag resolves locally` | The tag exists in the local repository |
| `tag is on the remote` | The remote has the tag |
| `local and remote tags agree` | Both resolve to the same commit |
| `tag points at the expected commit` | Only with `--expect-sha` |

Every check must pass. The release is not finished otherwise.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | The release is present and correct |
| 1 | The release is missing, or does not match |
| 2 | Bad usage |

## `scripts/release_announce.py`

Sends the announcement.

### Flags

| Flag | Effect |
|---|---|
| `--version V` | Required. The released version |
| `--message TEXT` | The announcement. `-` reads stdin |
| `--message-file PATH` | The announcement, from a file |
| `--webhook URL` | Where to send it. Slack is detected from the URL shape |
| `--output PATH` | Write to a file instead of sending |
| `--verified` | Assert the release has been verified |
| `--allow-unverified` | Send without asserting verification |
| `--dry-run` | Print the message without sending it |

The script refuses to send until the release has been verified. Pass
`--verified` once `release_verify.py` has passed.

A Slack webhook (`hooks.slack.com`) gets Slack's block format. Any other
webhook gets a plain JSON body with `text`, `message` and `release` keys.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | The announcement was sent, or written |
| 1 | The webhook refused, or the verification gate failed |
| 2 | Bad usage, or no message |

## Troubleshooting

### "the working tree has uncommitted changes"

Commit or stash them. A release should be reproducible from the tag alone.

### "branch X has commits that are not on the remote"

Push the branch. Releasing a branch that only exists on your machine
means the tag points at something nobody else can fetch.

### "tag X already exists"

Pick another version. Do not delete and re-create the tag — a moved tag
breaks anyone who already fetched it. If the version was genuinely wrong,
cut a new one and say what happened.

### The version came out as a patch when it should be a minor

The repository does not use `feat:` prefixes, so the classifier cannot
tell a feature from a fix. Pass `--version` explicitly, and mention in the
changelog that the version was set by hand.

### The changelog says "Other Changes" for everything

The repository does not use conventional commits. The commits are still
there — they are just not categorised. Either accept it, or rewrite the
changelog by hand, which is what the skill expects anyway.

### The release verifies but the tag is not on the remote

Check `git ls-remote origin 'refs/tags/<tag>*'`. If the tag is missing,
the push failed but the release was still created — the release exists
but points at a tag nobody can fetch. Create and push the tag, then
verify again.
