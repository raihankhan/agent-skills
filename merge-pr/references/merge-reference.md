# Merge reference

The scripts behind the `merge-pr` skill. They print JSON on stdout and use
exit codes to signal outcome.

Every script resolves the forge from the current checkout — run them from
inside the repository, or pass `--repo`.

---

## `scripts/pr_readiness.py`

The gate. Checks everything that must be true before a merge, and reports
what is still outstanding.

### Flags

| Flag | Effect |
|---|---|
| `--pr N` | Required. PR/MR number |
| `--repo host/project/repo` | Empty = the current repository |
| `--provider github\|gitlab` | Override host detection |
| `--host HOST` | Force a host |
| `--dry-run` | Print the resolved target without calling the forge |

### Output

```json
{
  "title": "Add SSO",
  "url": "https://github.com/owner/repo/pull/42",
  "state": "open",
  "draft": false,
  "author": "someone",
  "headSha": "abc123",
  "headRef": "feature/sso",
  "baseRef": "develop",
  "mergeable": true,
  "mergeableState": "clean",
  "approvals": ["reviewer"],
  "changesRequested": [],
  "staleApproval": false,
  "unresolvedComments": 0,
  "checks": {
    "counts": {"passed": 7},
    "failing": [],
    "pending": [],
    "allPassed": true
  },
  "blockers": [],
  "warnings": [],
  "ready": true,
  "provider": "github",
  "repo": "owner/repo",
  "pr": 42
}
```

### The blockers

| Reason | Meaning |
|---|---|
| `not open` | Already merged, closed, or never existed |
| `is a draft` | Mark it ready for review first |
| `checks still running` | A check has not finished — do not merge against a half-run |
| `checks failing` | A check failed — run `fix-ci` first |
| `no approving review` | Nobody has approved this change |
| `changes requested` | A reviewer asked for changes |
| `approval is stale` | The branch was pushed after the approval |
| `unresolved conversations` | Comments are still open |
| `not mergeable` | Conflicts, or the target branch moved |

### The warnings

| Reason | Meaning |
|---|---|
| `no checks ran` | Nothing is proving the change works |

A warning is not a blocker. It is information the agent should relay, not a
reason to refuse.

### How a stale approval is detected

Every approving review records the commit it was given. The script collects
those commit SHAs and compares them against the current head commit. If the
head is not among them, the reviewer approved code that no longer exists.

This is the blocker that catches people. A PR approved at 10:00, pushed to
at 10:05, and merged at 10:30 has an approval for something else.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | The PR is ready to merge |
| 1 | The PR is blocked; the reasons are in `blockers` |
| 2 | Bad usage |

---

## `scripts/pr_merge.py`

Performs the merge.

### Flags

| Flag | Effect |
|---|---|
| `--pr N` | Required. PR/MR number |
| `--method merge\|squash\|rebase` | Override the merge strategy |
| `--delete-branch` | Delete the source branch after merging |
| `--no-delete-branch` | Keep it |
| `--commit-title TEXT` | Title for the merge commit |
| `--commit-message TEXT` | Body for the merge commit |
| `--no-delete-branch-on-forge` | Do not ask the forge to delete the branch either |
| `--repo host/project/repo` | Empty = the current repository |
| `--dry-run` | Print the resolved target without merging |

### Output

```json
{
  "merged": true,
  "url": "https://github.com/owner/repo/pull/42",
  "provider": "github",
  "repo": "owner/repo",
  "pr": 42,
  "method": "repository default",
  "branchDeletedByForge": true
}
```

### The merge strategy

The strategy follows the repository's own convention. On GitHub the
`merge_method` parameter is only sent when `--method` was given, so the
repository's configured method applies. On GitLab `merge_method` is sent
only when `--method` was given, and the project's default otherwise.

Imposing squash on a repository that does not squash changes the history
everybody downstream sees. Only pass `--method` when the user asked for
one.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | The merge succeeded; the URL is on stdout |
| 1 | The forge refused |
| 2 | Bad usage |

---

## `scripts/pr_close_ticket.py`

Finds the Jira ticket linked to the PR/MR and moves it to a done state.

### Flags

| Flag | Effect |
|---|---|
| `--pr N` | Required. PR/MR number |
| `--ticket KEY` | The Jira key. Empty = find one in the PR title or body |
| `--status STATUS` | The status to move to. Default `Done` |
| `--comment TEXT` | A comment to leave on the ticket before closing it |
| `--no-close` | Find the ticket but do not transition it |
| `--repo host/project/repo` | Empty = the current repository |
| `--dry-run` | Print the resolved target |

### Output

```json
{
  "ticket": "ABC-123",
  "status": "Done",
  "closed": true,
  "transition": "Done"
}
```

### How the ticket is found

The PR/MR title and body are searched for a Jira key — two or more
uppercase letters, a dash, and a number. `ABC-123` in either place is
enough. `--ticket` overrides the search.

No ticket is not an error. Not every change has one; the script says so and
stops.

### How the transition is chosen

The available transitions are read from Jira, and the one whose **name**
matches the requested status is used — the transition id differs between
Jira configurations, the name does not. If no transition carries that name,
one whose destination state is `Done`, `Closed`, `Resolved` or `Completed`
is used instead.

If neither exists, the script prints the available transitions and leaves
the ticket alone. A ticket moved to the wrong state is worse than one left
open.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | The ticket was transitioned, or was found but `--no-close` was passed |
| 1 | No ticket was found, or the transition was refused |
| 2 | Bad usage |

---

## `scripts/pr_comment.py`

Posts the closing note on the PR/MR.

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

---

## Troubleshooting

### "could not determine the remote URL"

The current directory is not a git repository with a remote, or the remote
is not called `origin`. Run the script with `--repo` pointing at a
checkout, or `--host` and `--provider` explicitly.

### "gh is not authenticated" / "glab is not authenticated"

Run `gh auth login` or `glab auth login`. The scripts refuse to continue
without a working CLI — a merge that half-applied is worse than none.

### The GitLab approvals list is empty

Approvals on GitLab need the rule to be configured on the project, and the
merge request must have an approval from a user other than the author. The
`approvalsLeft` field says how many are still outstanding.

### The unresolved count looks too high

GitLab reports `resolved` as `false` on open notes and as `null` on notes
that were never resolved. Both count as unresolved, and system notes — the
"changed the description" style entries — are excluded.

### The ticket says "no 'Done' transition"

The board calls its done state something else. The script lists the
available transitions; pass the right one with `--status`. If the board has
no done transition at all, leave the ticket open and report it.

### The merge was refused with "Head branch was modified"

Something pushed to the branch between the readiness check and the merge.
Re-run `pr_readiness.py` — the approval may now be stale.

### The branch was not deleted

On GitHub the branch is deleted by the forge when the repository setting
allows it. On GitLab it is deleted when `should_remove_source_branch` was
sent and the project allows it. If the branch survives, delete it
explicitly — but only ever the PR's own source branch.
