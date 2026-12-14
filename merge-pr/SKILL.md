---
name: merge-pr
description: Merge an approved pull request or merge request and close the loop. Auto-detects GitHub vs GitLab, verifies the checks are green and that the approval is not stale, checks for unresolved conversations and conflicts, merges with the repository's own strategy, deletes the branch, closes the linked Jira ticket, and comments the outcome on the PR.
when_to_use: The user wants an approved PR or MR merged and its paperwork finished. Examples: "merge PR 42", "merge my MR once CI is green", "merge the approved pull request", "finish the merge and close the ticket", "merge and clean up the branch", "is PR 42 ready to merge".
argument-hint: "<pr-number-or-url> [--method=merge|squash|rebase] [--keep-branch] [--no-ticket] [--dry-run]"
---

# Merge PR

Merging is the last step of the loop, and it is the step that is usually
left half-done: the PR is merged but the branch is still there, the
ticket is still open, and nobody wrote down what happened.

This skill merges and then finishes.

**Inputs**: `$1` — the PR/MR number or URL. Optional: `--method`,
`--keep-branch`, `--no-ticket`, `--dry-run`.

---

## Step 1 — Check readiness

```bash
python3 scripts/pr_readiness.py --pr <N>
```

```json
{
  "title": "Add SSO",
  "author": "someone",
  "headSha": "abc123",
  "mergeable": true,
  "approvals": ["reviewer"],
  "staleApproval": false,
  "unresolvedComments": 0,
  "checks": {"counts": {"passed": 7}, "failing": [], "pending": [], "allPassed": true},
  "blockers": [],
  "warnings": [],
  "ready": true
}
```

`ready: true` means every check passed. The script lists the reasons if
not:

| Blocker | What it means |
|---|---|
| `checks still running` | Wait — do not merge against a half-finished run |
| `checks failing` | Run `fix-ci` first |
| `no approving review` | Nobody approved this |
| `changes requested` | A reviewer asked for changes |
| `approval is stale` | The branch was pushed after the approval |
| `unresolved conversations` | Comments are still open |
| `not mergeable` | Conflicts, or the target branch moved |
| `is a draft` | Mark it ready first |

**`approval is stale` is the one that catches people.** A PR approved at
10:00, pushed to at 10:05, and merged at 10:30 has an approval for code
that no longer exists. The reviewer approved something else. The script
detects this by comparing the commit the review was given against the
current head commit.

**Do not merge past a blocker.** Report the blockers and stop. If the
user explicitly says to merge anyway, that is their call — but say what
is being skipped and why, in the comment you leave.

Warnings are not blockers. `no checks ran` is a warning — nothing is
proving the change works, but it is not a reason to refuse.

---

## Step 2 — Confirm with the user

Merging is not reversible in the way a commit is. Show the user:

- the PR/MR title and URL
- the head commit being merged
- the merge method
- that the checks were green
- who approved it

Then merge. If the user asked for a merge explicitly, do not ask again
— show the summary and proceed.

---

## Step 3 — Merge

```bash
python3 scripts/pr_merge.py --pr <N> --delete-branch
```

| Flag | Effect |
|---|---|
| `--method merge\|squash\|rebase` | Override the merge strategy |
| `--delete-branch` | Delete the source branch after merging |
| `--no-delete-branch` | Keep it |
| `--commit-title TEXT` | Title for the merge commit |
| `--commit-message TEXT` | Body for the merge commit |

**The method follows the repository's own convention.** Do not impose
squash on a repository that does not squash — it changes the history
everyone downstream sees. Only pass `--method` when the user asked for a
specific one.

`--delete-branch` is worth passing by default. A merged branch is dead
weight, and on a busy repository it hides which work is still in flight.

---

## Step 4 — Close the ticket

The ticket is the tracker for the change. A merge that leaves it open
means the work still looks outstanding to everyone watching the board.

```bash
python3 scripts/pr_close_ticket.py --pr <N> --status Done
```

The ticket is found from the PR title or body — a Jira key like `ABC-123`
in either place is enough. Override it with `--ticket ABC-123` if the
PR does not name one.

The script reads the available transitions and picks the one that reaches
the requested status, so it works whatever the board calls its done
state. If there is no such transition, it says which ones exist and
leaves the ticket alone — a ticket moved to the wrong state is worse than
one left open.

Pass `--comment` to leave a note on the ticket before closing it.

**If no ticket can be found, that is not an error.** Not every change
has one. Say so in the report and move on.

---

## Step 5 — Comment on the PR

Leave the closing note:

```bash
python3 scripts/pr_comment.py --pr <N> --body-file /tmp/merge-comment.md
```

```markdown
## Merged

Merged `abc123` into `develop` using the **squash** strategy.

**Checks:** all green (7 passed)
**Approved by:** reviewer
**Ticket:** ABC-123 — closed

**Branch:** deleted
```

This is what the next person reads to know the change landed and what
happened to it.

---

## Step 6 — Report

Tell the user:

- the PR/MR number and its URL
- the commit that was merged, and into which branch
- the merge method used
- the check results and the approver
- the ticket, and whether it was closed
- whether the branch was deleted
- anything you left undone

If you merged past a blocker on the user's instruction, say so
explicitly and name the blocker.

---

## Guardrails

- Never merge without a green check run, unless the user has explicitly
  told you to merge anyway. Say which check was not green.
- Never merge a stale approval without saying so. The approval was for
  different code.
- Never merge a draft.
- Never merge with unresolved conversations, unless told to.
- Never move the ticket to the wrong state to make it look closed. If
  there is no done transition, leave it open and report it.
- Never delete a branch that is not the PR's source branch.
- Never delete the target branch.
- Never merge into a branch other than the PR's base branch.
- If the forge CLI is not authenticated, stop and tell the user how to
  authenticate.

## Scripts

| Script | Purpose | Exit codes |
|---|---|---|
| `scripts/pr_readiness.py` | Check everything that must be true first | 0 ready · 1 blocked |
| `scripts/pr_merge.py` | Perform the merge | 0 merged · 1 refused |
| `scripts/pr_close_ticket.py` | Close the linked Jira ticket | 0 closed · 1 refused |
| `scripts/pr_comment.py` | Post the closing note on the PR | 0 posted · 1 refused |

See [`references/merge-reference.md`](references/merge-reference.md) for
the full script reference and the troubleshooting notes.
