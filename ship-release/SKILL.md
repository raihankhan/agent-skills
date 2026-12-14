---
name: ship-release
description: Cut and publish a release end to end. Reads the repository, computes the next semantic version from the commits since the last tag, generates a categorised changelog, creates and pushes the tag, publishes the release to GitHub or GitLab, verifies it actually exists, and announces it. Auto-detects GitHub vs GitLab and uses gh or glab accordingly.
when_to_use: The user wants to cut a release. Examples: "ship a release", "cut a release", "publish v1.2.0", "release the current version", "make a new release and announce it", "tag and publish a release", "create a release from the develop branch".
argument-hint: "<version> [--draft] [--prerelease] [--dry-run] [--no-announce]"
---

# Ship Release

A release is not a tag. It is a version, a changelog, a tag, a published
release, a verification that it exists, and an announcement — in that
order, with a gate before each irreversible step.

The parts that other tools stop at — publishing, verifying, announcing —
are the parts this skill exists for.

**Inputs**: `$1` — the version. Optional: `--draft`, `--prerelease`,
`--dry-run`, `--no-announce`.

If no version is given, compute one in Step 1 and confirm it with the
user before publishing.

---

## Step 1 — Plan

Everything in this step is read-only. Nothing is written, tagged or
published.

```bash
python3 scripts/release_plan.py
```

Prints JSON:

```json
{
  "version": "v1.3.0",
  "previousTag": "v1.2.0",
  "bumpType": "minor",
  "branch": "main",
  "clean": true,
  "commitCount": 14,
  "commits": [
    {"type": "feat", "scope": "auth", "breaking": false, "description": "add SSO", "sha": "abc123"}
  ],
  "changelog": "## [v1.3.0] - 2026-12-14\n\n### Features\n\n- **auth:** add SSO (abc123)\n",
  "date": "2026-12-14"
}
```

**The version is derived, not invented.** A breaking change bumps the
major, a `feat:` the minor, a `fix:` the patch. The classification reads
the conventional commit prefix — `feat:`, `fix:`, `chore:` — and the
`BREAKING CHANGE:` footer. If the repository does not use conventional
commits, the version will come out as a patch; say so and ask the user
what they want rather than guessing a minor.

**The tag format follows the repository's own.** A repo that tags
`release-v0.26.0` gets `release-v0.27.0`, not `v0.27.0`. The `tagFormat`
field in the plan shows the prefix and separator it detected.

**Check the plan before you act on it.** The script will refuse to plan
with uncommitted changes. If the branch is not the one you expect — a
release usually comes off `main`, not `develop` — stop and ask.

Confirm with the user:

- the version
- the branch
- that the changelog matches what they expect to ship

**Nothing irreversible has happened yet.** This is the point to get the
version wrong, not after the tag is pushed.

---

## Step 2 — Write the changelog

`release_plan.py` produces a draft. Review it and adjust it by hand — a
generated changelog is a starting point, not a finished document.

Save it to a file:

```bash
python3 scripts/release_plan.py > /tmp/release-plan.json
# write the notes, then:
```

A good changelog says what changed and why it matters, in the reader's
terms. A list of commit messages is not a changelog. The commit subjects
are raw material; the changelog is the edit.

Keep the repository's existing changelog format if it has one. If it
follows Keep a Changelog, keep that shape.

---

## Step 3 — Publish

This is the irreversible part. It creates the tag, pushes it, and creates
the release.

```bash
python3 scripts/release_publish.py \
  --tag v1.3.0 \
  --name "v1.3.0" \
  --notes-file /tmp/release-notes.md
```

The script has gates in front of it:

| Gate | Why |
|---|---|
| the working tree must be clean | A release from a dirty tree is unreproducible |
| the branch must be pushed | Otherwise the tag points at commits nobody else has |
| the tag must not already exist | A second tag on the same commit is a mistake, not a retry |

If a gate fails, the script stops and says why. Fix the cause and run it
again — do not pass `--allow-dirty` to get past it.

**Never delete or move a published tag.** If the version was wrong, cut a
new one and say what happened. A moved tag breaks anyone who already
fetched it.

**Add `--dry-run` first** if you want to see exactly what will run.

### Publishing assets

If the release ships built artifacts, build them and upload them before
publishing, so the release is complete when it appears:

```bash
# build...
gh release create v1.3.0 ./dist/* --notes-file /tmp/release-notes.md
```

`release_publish.py` does not build. It publishes what exists. Build
first, verify the artifacts are there, then publish.

### A draft first

`--draft` creates the release as a draft — visible, but not announced and
not a tag anyone will pull by accident. Use it when you want a second
pair of eyes before the tag exists.

---

## Step 4 — Verify

A publish command that exits zero is not proof that the release is there.

```bash
python3 scripts/release_verify.py --tag v1.3.0
```

```json
{
  "tag": "v1.3.0",
  "ok": true,
  "checks": [
    {"check": "release exists", "ok": true},
    {"check": "has release notes", "ok": true, "detail": "842 characters"},
    {"check": "is published, not a draft", "ok": true},
    {"check": "tag resolves locally", "ok": true, "detail": "abc1234"},
    {"check": "tag is on the remote", "ok": true, "detail": "abc1234"}
  ],
  "url": "https://github.com/owner/repo/releases/tag/v1.3.0"
}
```

Every check must pass. If one does not — the tag is not on the remote,
the release has no notes, it is still a draft — the release is not
finished. Fix it and verify again.

**Do not skip this step.** It is the difference between "I published it"
and "it is published".

---

## Step 5 — Announce

The last edge. The release exists and now people know.

```bash
python3 scripts/release_announce.py \
  --version v1.3.0 \
  --message-file /tmp/announcement.md \
  --webhook "$SLACK_WEBHOOK"
```

The announcement script refuses to send until the release has been
verified — pass `--verified` once Step 4 has passed. A message about a
release that does not exist is worse than no message.

A Slack webhook is detected from its URL shape. A generic webhook gets a
plain JSON body. To hand the announcement to another system instead,
write it to a file:

```bash
python3 scripts/release_announce.py \
  --version v1.3.0 \
  --message-file /tmp/announcement.md \
  --output /tmp/release-announcement.json
```

**Never put a webhook URL in the repository.** Read it from the
environment, and if it is not set, ask the user where to announce rather
than guessing.

Skip this step when `--no-announce` was passed.

---

## Step 6 — Report

Tell the user:

- the version and what the bump was based on
- the branch it was cut from
- the release URL
- the verification checks and their results
- whether it was announced, and where
- anything you left undone

If the release was a draft, say that clearly — a draft is not published.

---

## Guardrails

- Never tag, publish or announce without showing the user the version and
  the changelog first. Tags are hard to move.
- Never publish from a dirty working tree.
- Never publish a branch that has not been pushed. The tag would point
  at commits nobody else can fetch.
- Never re-use an existing tag for a new release. Bump the version.
- Never claim the release exists without having run `release_verify.py`
  and seen it pass.
- Never announce before verifying.
- Never commit a webhook URL, a token or a credential.
- Never delete or move a published tag. If the version was wrong, cut a
  new one and say what happened.
- If the forge CLI is not installed or not authenticated, stop and tell
  the user how to authenticate.

## Scripts

| Script | Purpose | Exit codes |
|---|---|---|
| `scripts/release_plan.py` | Compute the version and draft the changelog | 0 ok · 1 dirty tree |
| `scripts/release_publish.py` | Tag, push and publish | 0 published · 1 refused |
| `scripts/release_verify.py` | Confirm the release exists and is correct | 0 ok · 1 missing or wrong |
| `scripts/release_announce.py` | Send the announcement | 0 sent · 1 refused |

See [`references/release-reference.md`](references/release-reference.md) for
the full script reference and the troubleshooting notes.
