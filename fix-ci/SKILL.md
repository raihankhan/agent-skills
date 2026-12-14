---
name: fix-ci
description: Diagnose and fix a failing CI run on a pull request or merge request. Auto-detects GitHub vs GitLab, pulls the first real error rather than the tail of the log, classifies the failure as bug / flaky / environment / pipeline / security, reproduces it in an isolated worktree, fixes it, pushes, watches the checks to completion, and comments the diagnosis on the PR.
when_to_use: The user wants a failing CI run diagnosed and fixed. Examples: "fix the failing CI on PR 42", "the checks on my MR are red", "CI is failing, work out why and fix it", "why is the build broken on this PR", "fix the GitHub Actions failure", "get the pipeline green again".
argument-hint: "<pr-number-or-url> [--max-iterations=N] [--dry-run] [--no-comment]"
---

# Fix CI

A failing check is a loop, not a puzzle: read the first error, classify it,
reproduce it, fix it, push, watch the checks, report.

The loop ends when the checks pass, when the failure turns out not to be
yours to fix, or when it stops making progress.

**Inputs**: `$1` — the PR/MR number or URL. Optional: `--max-iterations`
(default 5), `--dry-run`, `--no-comment`.

---

## The one rule that matters

**Read the first error, not the tail of the log.**

One broken import produces hundreds of downstream failures. The tail of a
CI log is where the noise is; the cause is near the top, at the first
error. `scripts/ci_status.py` does this for you — it pulls the failing
check's log and returns the first error with a little context.

---

## Step 1 — Resolve the target

```bash
python3 scripts/ci_status.py --pr <N> --include-logs
```

Prints JSON:

```json
{
  "status": "failing",
  "total": 7,
  "counts": {"passed": 5, "failed": 2},
  "failing": [
    {"name": "unit-tests", "state": "failed", "firstError": "..."}
  ],
  "allPassed": false
}
```

If the PR was given as a URL, take the number from it. If the user gave no
PR, resolve the one for the current branch:

```bash
gh pr view --json number -q .number     # GitHub
glab mr view -o json | jq -r .iid       # GitLab
```

If `status` is `passing`, stop — there is nothing to fix. Say so and exit.

If `status` is `running`, the checks have not finished. Wait with
`scripts/ci_watch.py` rather than reading a partial log.

---

## Step 2 — Classify the failure

```bash
python3 scripts/ci_classify.py --log-file <path>
```

Each failing check gets its own classification. Five classes, and the class
decides what happens:

| Class | What it means | What to do |
|---|---|---|
| `bug` | The change broke something | Fix the code |
| `flaky` | The test is unreliable | Find the nondeterminism — **never** weaken the test |
| `environment` | The check cannot reach something it needs | Check the base branch; probably not yours |
| `pipeline` | The CI configuration is wrong | Fix the config, not the code |
| `security` | A scanner found vulnerabilities or secrets | Upgrade the dependency or base image — never suppress the scan |

The script records the evidence it used, and says so when the evidence is
conflicting.

**On `flaky`** — the guidance is not optional. Do not add a retry, do not
weaken an assertion, do not set `continue-on-error`, and do not delete the
test. Those hide the defect rather than fixing it. Find the source of the
nondeterminism (shared state, ordering, timing, a real network call in a
test). If it genuinely cannot be fixed now, quarantine it with an owner and
a removal date, and say clearly in the PR comment that you did.

**On `security`** — a vulnerability scanner failing is not a test failure.
Do not suppress the scan, lower its threshold, or add an ignore entry to
make it pass. Upgrade the affected dependency or base image. If the
vulnerability genuinely does not apply, record the accepted risk with a
justification and an owner, and say so in the PR comment.

**On `environment`** — do not change application code. Step 3 tells you
whether the failure is even yours.

---

## Step 3 — Reproduce, and decide ownership

```bash
python3 scripts/ci_reproduce.py --pr <N>
```

Creates a throwaway worktree at the PR's head commit and prints the paths
to run at the head and at the base:

```json
{
  "worktree": "/tmp/fix-ci-owner-repo-42",
  "headSha": "abc123",
  "baseSha": "def456",
  "commands": {
    "atHead": "cd /tmp/... && <your failing command>",
    "atBase": "git -C /tmp/... checkout --detach def456 && cd /tmp/... && <your failing command>"
  }
}
```

Run the failing command at the head. Then check out the base and run it
again:

```bash
git -C /tmp/fix-ci-owner-repo-42 checkout --detach <baseSha>
cd /tmp/fix-ci-owner-repo-42 && <the same failing command>
```

| Head fails | Base fails | Conclusion | Action |
|---|---|---|---|
| yes | no | The change caused it | Fix it (Step 4) |
| yes | yes | Pre-existing breakage | Report it; the change is not the cause |
| no | — | Cannot reproduce locally | Keep going — see below |
| no | yes | The base is worse | Almost certainly not yours |

**"Cannot reproduce locally" is a finding, not a failure.** It is a
legitimate outcome and you must report it as one, together with the
differences between your machine and CI, which are the usual cause:

- operating system and version
- language runtime and dependency versions
- environment variables and secrets present in CI but not locally
- timezone and locale
- parallelism and test ordering
- network access, and services CI can reach that you cannot
- CPU count and available memory

Enumerate the ones you checked. "Cannot reproduce, probably fine" is not an
answer.

---

## Step 4 — Fix it

Work in the worktree from Step 3, not in the user's checkout. Their
working state stays untouched.

Follow the repository's own conventions — read neighbouring code, match its
style, its error handling and its test patterns.

Run the project's real verification commands before you push. Find them in
the Makefile, the package scripts, or the CI configuration — the CI
configuration is the most reliable source, because it is the command that
just failed.

**Do not weaken the test to make it pass.** A test that fails because the
code is wrong is telling you the truth. If the test itself is wrong, say
so explicitly and explain why in the PR comment.

---

## Step 5 — Commit and push

```bash
cd <worktree>
git add <the files you changed>
git commit -m "<imperative summary>"
git push origin HEAD:<the PR's head branch>
```

Commit only the files the fix touches. Never `git add -A`.

Push to the PR's existing head branch. Do not create a new branch and do
not force-push over someone else's work. If the branch has commits you did
not make, stop and ask.

---

## Step 6 — Watch the checks

```bash
python3 scripts/ci_watch.py --pr <N> --timeout 1800
```

Polls until every check leaves the pending state, or the timeout expires.
Returns the real state — do not report success from the absence of an
error.

| Result | What it means | What next |
|---|---|---|
| `allPassed: true` | The fix worked | Step 7 |
| `status: failing` | Still red | Go to Step 2 with the new error — the classification may have changed |
| `timedOut: true` | Checks never finished | Report the timeout and the last state; do not claim success |

If it is still failing, loop back to Step 2. **Stop after
`--max-iterations` iterations (default 5)**, and report where you got to
and what is still failing. A loop that never terminates is worse than one
that stops and reports.

If the failure changed class between iterations — from `bug` to `flaky`,
say — say that in the report. It changes what the next person should do.

---

## Step 7 — Comment on the PR

Leave the diagnosis on the PR, so the next person does not have to
reconstruct it:

```bash
python3 scripts/ci_comment.py --pr <N> --body-file /tmp/fix-ci-comment.md
```

The comment should carry:

```markdown
## CI failure

**Classification:** bug — a test assertion failed in the changed code

**First error**
```
<the first error, not the tail>
```

**Cause**
<what was actually wrong>

**Fix**
<what changed, and which files>

**Verification**
- `<the command you ran>` — passes locally
- CI checks: all green

**Notes**
<anything a reviewer needs — a quarantine, a flaky test, an environment
difference that stopped local reproduction>
```

Skip this step when `--no-comment` was passed.

---

## Step 8 — Clean up and report

Remove the worktree once the branch is pushed — the PR carries the branch,
the worktree is just scratch space:

```bash
python3 scripts/ci_reproduce.py --pr <N> --remove
```

Or `git worktree remove --force <path>`.

Then tell the user:

- the PR/MR number and its URL
- the classification, and the evidence behind it
- what was changed
- the commands you ran and their actual outcomes
- the final CI state, confirmed by `ci_watch.py` and not assumed
- anything left undone, and anything that surprised you

**Never claim the build passed if it did not.** A green result you did not
observe is not a green result.

---

## Guardrails

- Never fabricate a CI result, a check name, or an error message. If you
  did not see it, do not report it.
- Never weaken a test, add a retry, or set `continue-on-error` to make a
  check pass. That hides the defect.
- Never delete a failing test to make the suite green.
- Never force-push over someone else's commits. If the head branch has
  commits you did not make, stop and ask.
- Never commit credentials, `.env` files or tokens.
- Never merge the PR. That is `merge-pr`'s job, and only after a human has
  approved it.
- If the forge CLI is not installed or not authenticated, stop and tell the
  user how to authenticate rather than working around it.
- If the failure is not caused by the change, say so plainly. Do not make a
  change to look busy.

## Scripts

| Script | Purpose | Exit codes |
|---|---|---|
| `scripts/ci_status.py` | Read the checks and the first error | 0 ok · 1 refused |
| `scripts/ci_classify.py` | Classify a failure from its log | 0 classified · 1 no log |
| `scripts/ci_reproduce.py` | Create or remove the isolated worktree | 0 ok · 1 failed |
| `scripts/ci_watch.py` | Wait for the checks to finish | 0 all passed · 1 failed or timed out |
| `scripts/ci_comment.py` | Post the diagnosis on the PR | 0 posted · 1 refused |

See [`references/ci-reference.md`](references/ci-reference.md) for the full
script reference and the troubleshooting notes.
