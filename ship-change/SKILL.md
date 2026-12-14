---
name: ship-change
description: Implement a change, then ship it end to end — commit on a branch, push, open a merge request or pull request against the base branch, and file a Jira ticket on a board in a sprint. Use when the user asks to implement something and also raise an MR/PR and a Jira ticket, or asks to "ship" a change. Auto-detects GitHub vs GitLab and uses gh or glab accordingly, and uses acli for all Jira work.
when_to_use: The user wants a change implemented AND tracked — typically "implement X, open an MR/PR against develop, and create a Jira ticket", "ship this", or "raise a ticket for this fix". Also use to change the saved settings — "use the other Jira board", "base branches on main".
argument-hint: "<what to implement> [target board url] [base branch]"
---

# Ship Change

Take a change from "not written" to "merged request + tracked ticket".

The workflow is deliberately linear and each step has a script that can be
dry-run first. Never skip the verification step — a merge request that does not
build is worse than no merge request.

## Configuration model

The skill ships generic defaults in `defaults.json` next to this file. It holds
no site-specific data, and it is **never written to**.

Your settings live in a separate file outside the skill directory, resolved at
run time from whichever agent is running (Claude Code, Codex or Puku CLI). The
agent fills it in on the first run by asking you, then reuses it silently.

```text
ship-change/defaults.json                   shipped defaults — read only
<agent home>/skills/ship-change/config.json  your saved settings
```

The agent home is `$CLAUDE_CONFIG_DIR` or `$CODEX_HOME` when set, otherwise
the first of `~/.claude`, `~/.codex`, `~/.puku-cli` that exists. Check it
with `python3 scripts/config.py --show-paths`.

## Scripts

All scripts live in `scripts/` next to this file. They print JSON on stdout and
use exit codes to signal outcome.

| Script | Purpose | Exit codes |
|---|---|---|
| `scripts/config.py` | Resolve, persist and report the configuration | 0 ok · 1 missing values · 2 bad usage |
| `scripts/detect_host.py` | Decide GitHub vs GitLab from the git remote | 0 detected · 1 unknown host |
| `scripts/create_mr.py` | Create the MR/PR with the right CLI | 0 created · 1 CLI refused · 2 bad usage |
| `scripts/create_jira_ticket.py` | Create the Jira work item in a sprint via `acli` | 0 created · 1 refused · 2 bad usage |

## Step 1 — Resolve configuration

```bash
python3 scripts/config.py
```

Returns the merged configuration (defaults + your saved settings + any
`--set` overrides) plus:

- `_missing` — the required keys that are still empty
- `_userConfigPath` — where your settings are stored
- `_userConfigExists` — whether that file is there yet

**If `_missing` is non-empty, you MUST ask the user for each missing value.**
Do not invent a board URL, an assignee, or a base branch.

Ask with the `AskUserQuestion` tool, offering:
- the board URL the user already gave in this conversation, if any;
- any board URL found in the repo (README, `.gitlab-ci.yml`, past `acli` usage);
- otherwise an open text field for the user to paste one.

The board URL is accepted in either shape and the project key, board id and
site are derived from it:

```
https://site.atlassian.net/jira/software/projects/AB/boards/1234
https://site.atlassian.net/jira/software/board/1234
```

### What to ask for, and what to detect

| Key | How to resolve it |
|---|---|
| `jira.boardUrl` | **Ask.** It cannot be guessed. |
| `jira.assigneeEmail` | **Ask**, offering `@me` (the authenticated `acli` user) as an option. |
| `git.targetBranch` | **Detect**, then let the user confirm. |

Detect the base branch rather than asking for it blind:

```bash
python3 scripts/config.py --detect-branch
```

That prints `develop`, `main` or `master` — whichever exists on the remote.
Offer it as the default. If it prints nothing, ask.

### Persisting the answers

**Never hand-edit JSON with the Edit tool.** Use the script, which writes the
file atomically with owner-only permissions:

```bash
python3 scripts/config.py --save jira.boardUrl=<url> --save jira.assigneeEmail=<email> \
                          --save git.targetBranch=<branch>
```

`--save` is repeatable and merges into the existing file, so unrelated keys
survive. The derived values (`jira.site`, `jira.projectKey`, `jira.boardId`)
are computed from the board URL at read time — you only need to save
`jira.boardUrl`.

Then re-resolve and show the user the result:

```bash
python3 scripts/config.py
```

### Changing settings later

When the user asks to change something — "use the other board", "base
branches on main", "assign it to me" — save just that key and re-resolve:

```bash
python3 scripts/config.py --save git.targetBranch=main
python3 scripts/config.py
```

To remove a setting entirely, use `--unset KEY.PATH`. To wipe everything and
start over, use `--reset`.

## Step 2 — Detect the host

```bash
python3 scripts/detect_host.py
```

Reads the `origin` remote, resolves SSH aliases through `~/.ssh/config`, and
classifies the host:

- `provider: "github"` → use `gh`
- `provider: "gitlab"` → use `glab`

It also reports `cliAvailable` and `cliAuthenticated`. If
`cliAuthenticated` is false, tell the user which CLI needs authenticating
(`gh auth login` or `glab auth login`) and stop before creating anything — a
half-created MR and an untracked ticket is the worst outcome.

Self-hosted GitLab works as long as the host name contains `gitlab`; anything
else needs `--host` and `--provider` passed explicitly.

## Step 3 — Implement the change

This is the substance of the task. Follow the repository's existing
conventions — read neighbouring code, match its style, its error handling and
its test patterns.

Work on a branch, never on the base branch:

```bash
git fetch origin
git checkout -b <type>/<slug> origin/<base>
```

`<type>/<slug>` follows `git.branchPrefix` from the config (default
`feature/`); match the repository's existing branch style instead if it
differs — `chore/`, `fix/`, `feat/` are all common.

Verify before committing. Run the project's own commands where you can find
them (Makefile, package scripts, CI config). The config's `verification`
section (`install`, `build`, `test`, `lint`) overrides the defaults per
invocation — read those from `config.json` and run each non-empty command.

Report what you ran and what it produced, including failures. Do not claim a
build passed if it did not.

## Step 4 — Commit

```bash
git add <files>
git commit -m "<imperative summary>"
```

Commit only the files the change touches — never `git add -A`, which sweeps in
`.env` files, credentials and unrelated work-in-progress.

Author identity comes from `commit.authorName` / `commit.authorEmail` in the
config. Leave those empty to use the repository's configured user.

**Never add an agent co-author trailer.** `commit.includeCoAuthor` is `false`
by default and should stay that way unless the user explicitly asks for one.

## Step 5 — Push the branch

```bash
git push -u origin <branch>
```

Set the author identity on the pushed commits only if the config asks for it:

```bash
git -c user.name="<name>" -c user.email="<email>" commit --amend --no-edit
```

(only when `commit.authorName` / `commit.authorEmail` are non-empty).

## Step 6 — Open the merge request / pull request

Write the description to a file first — long bodies are easier to review and
easier to re-run than a shell-quoted string.

```bash
cat > /tmp/mr-body.md <<'EOF'
## What changed
...

## Why
...

## Verification
- `go test ./...` — passes
...

## Notes / caveats
...
EOF
```

The description should cover what changed, why, how it was verified, and any
caveats a reviewer needs. Include the ticket key in it if one already exists.

Then:

```bash
python3 scripts/create_mr.py \
  --title "<title>" \
  --body-file /tmp/mr-body.md \
  --source-branch <branch> \
  --target-branch <base>
```

Add flags as needed: `--draft`, `--label` (repeatable), `--reviewer`
(repeatable), `--milestone`, `--auto-merge`, `--remove-source-branch`,
`--squash`, `--signoff`. `--target-branch` defaults to the config value, and
when that is empty the script resolves `develop` → `main` → `master` from the
remote. `--repo host/project/repo` targets a different repository than the one
in the current directory.

Use `--dry-run` first if you want to see the exact CLI invocation.

The script prints the resulting URL. **Capture it — the Jira ticket needs it.**

## Step 7 — File the Jira ticket

Resolve the sprint first so you can name it in the description:

```bash
acli jira board list-sprints --id <boardId> --state active --json
```

Then create the work item:

```bash
python3 scripts/create_jira_ticket.py \
  --project-key <KEY> \
  --board-id <ID> \
  --title "<ticket title>" \
  --description "<description>" \
  --assignee <email or @me> \
  --sprint active \
  --site <site>
```

`--sprint` accepts `active`, a numeric sprint id, or a sprint name.

The script prints the created key and URL, plus `sprintVerified` — the result
of reading the sprint field back off the created ticket.

**Sprint membership is only settable at creation time.** It rides in
`additionalAttributes.customfield_10020`. Setting it afterwards via
`acli jira workitem edit` does not work — the edit schema has no sprint key.
If `sprintVerified` is false, delete the ticket and recreate it.

Do not verify sprint membership with `acli jira sprint list-workitems` — newly
created items do not appear there until the board cache catches up, so a
correctly-placed ticket looks absent. The field is not in the default field
set either; read it with
`acli jira workitem view <KEY> --fields customfield_10020 --json`.

Description content — include the merge request URL and what was verified:

```
Implements the change in <MR/PR URL>.

## Summary
...

## Verification
...
```

## Step 8 — Report

Tell the user:
- the branch name;
- the MR/PR URL;
- the Jira key and URL;
- the commands you ran for verification and their outcome;
- anything you left undone or anything that surprised you.

Do not remove the branch or the worktree — the MR needs the branch. If you
created a temporary worktree, remove it once the branch is pushed:

```bash
git worktree remove <path>
```

The remote branch stays; it carries the MR.

## Guardrails

- Never fabricate a board URL, a ticket key, or an MR URL. If a step did not
  succeed, say so.
- Never create the ticket without the MR URL in it — the ticket is the tracker
  for the MR.
- Never commit credentials, `.env` files or tokens.
- Never force-push over someone else's work. If the branch already exists on
  the remote with commits you did not make, stop and ask.
- Never delete a ticket that already existed before this run.
- If `acli` or `glab`/`gh` is not authenticated, stop and tell the user how to
  authenticate rather than working around it.
- Never write to `defaults.json`. It is the shipped default and is read-only —
  user settings go to the user config file via `config.py --save`.
- Never hand-edit the user config file or `defaults.json` with the Edit tool.
  Use `config.py --save` / `--unset` so the write stays atomic and the file
  keeps its permissions.
- Never put credentials, tokens or personal data into the user config file.
  It holds a board URL, an assignee email and branch names — nothing else.

## Configuration reference

`defaults.json` in this directory holds the shipped defaults — generic values,
no site-specific data, never written to. Your own settings live in the user
config file and are written with `scripts/config.py --save`.

Every value can be overridden for a single invocation with `--set key.path=value`
on `scripts/config.py`. Keys prefixed with `$comment` are documentation and are
stripped at load time.

See `references/` for the full schema, the CLI flags each script accepts, and
the troubleshooting notes.
