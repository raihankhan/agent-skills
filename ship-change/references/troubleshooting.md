# Troubleshooting

## The skill asks for the board URL every time

The values were never persisted. Check where the user config is expected to
live:

```bash
python3 scripts/config.py --show-paths
```

If `userConfigExists` is `false` after a `--save`, the write went somewhere
else — for example the agent ran `--set` instead of `--save`. `--set` is
ephemeral by design; only `--save` writes to disk.

## The skill asks for the board URL again after it was saved

The user config path is resolved from the environment of the running agent. If
you installed the skill under one agent and are now running another, they may
resolve to different paths:

```bash
python3 scripts/config.py --show-paths
```

Set `CLAUDE_CONFIG_DIR`, `CODEX_HOME` or `PUKU_CONFIG_DIR` to keep the path
stable, or copy the file to the path the current agent reports.

## The user config file is corrupt

```bash
python3 scripts/config.py
```

reports the path and the parse error. Start over:

```bash
python3 scripts/config.py --reset
```

The skill then asks for everything again and rebuilds the file.

## The host is detected as `unknown`

`detect_host.py` could not classify the remote. Usually one of:

- **The repo has no remote.** Check `git remote -v`. The skill needs a remote to
  detect the provider.
- **A self-hosted instance whose name contains neither `github` nor `gitlab`**
  (a bare `code.example.internal`). Pass `--host` and `--provider` explicitly,
  or add the name to `GITHUB_HOSTS` / `GITLAB_HOSTS` in `detect_host.py`.
- **The remote points at a mirror or a fork** on a different host than you
  expect. Read the `remoteUrl` field in the output.

## `cliAvailable` is false

The CLI is not installed. Install it:

```bash
brew install gh          # GitHub
brew install glab        # GitLab
```

## `cliAuthenticated` is false even though the CLI works

`gh auth status` and `glab auth status` write to **stderr**. Run them
directly and read both streams:

```bash
gh auth status 2>&1
glab auth status 2>&1
```

`glab` scopes credentials per host. If it is logged in to `gitlab.com` but the
repo is on a self-hosted instance, the two will not match:

```bash
GITLAB_HOST=gitlab.example.internal glab auth status
```

## The MR or PR was not created

Check the CLI output on stderr. Common causes:

- **The branch has not been pushed.** Both CLIs need the head branch to exist
  on the remote. `git push -u origin <branch>` first.
- **The branch already has an open MR.** `glab mr list --source-branch <branch>`
  or `gh pr list --head <branch>`.
- **The base branch does not exist on the remote.** `git ls-remote --heads
  origin`.
- **The title or body was empty.** `create_mr.py` requires a non-empty
  `--body-file`; the path must exist or the script exits 2.

## The ticket was created but has no sprint

First, check the field explicitly — it is not in the default field set, so a
plain `acli jira workitem view AB-123` shows nothing for it even when the
sprint is set:

```bash
acli jira workitem view AB-123 --fields customfield_10020 --json
```

If the field is genuinely absent, delete the ticket and recreate it with
`--sprint active` (or an explicit sprint id). `create_jira_ticket.py` resolves
the sprint *before* building the payload, so a bad sprint selector fails
without creating anything, and it verifies the sprint after creation —
watch for `sprintVerified` in the output.

Do **not** use `acli jira sprint list-workitems` to verify. Newly created
items do not appear in its output until the board cache catches up, so a
correctly-placed ticket looks absent.

If `--sprint active` finds no active sprint, the board has no sprint in
flight. List them:

```bash
acli jira board list-sprints --id 1234 --json
```

## The ticket was rejected at creation

The error message names the problem:

| Error | Cause |
|---|---|
| `no value given for required property summary` | The payload used `title` instead of `summary` |
| `json: 'description' field must be in Atlassian Document Format (ADF)` | The payload used a plain string instead of ADF |
| `unknown flag: --site` | `acli jira workitem create` has no `--site` flag — the site comes from the acli config |
| `unknown field` on edit | `additionalAttributes` cannot be set after creation; only the sprint is create-time |
| `expected str, bytes or os.PathLike object, not int` | A board id was passed to `acli` as an integer; it must be a string |

## The ticket is on a different site than expected

`acli` talks to whichever site it is configured for. The browser URL and the
API host are often different — `example.atlassian.net` may be a proxy in front
of `jira-prod-1.prod.atl-paas.net`. Check what acli is pointed at:

```bash
acli jira board view --id 1234
```

The `Link` field shows the real API host.

## The ticket is not assigned

`--assignee` takes a Jira **email**, not a username. `@me` resolves to the
currently authenticated acli user. If the email does not match a Jira user,
the assignment is silently dropped — verify after creation:

```bash
acli jira workitem view AB-123
```

## The push was rejected

- **Non-fast-forward.** Someone else pushed to the branch. Fetch and rebase,
  or if the remote commits are yours, `git pull --rebase`. Do not force-push
  over commits you did not write.
- **Branch protection.** The base branch is protected and the push target was
  wrong. Check `git.targetBranch`.
- **Missing upstream.** `git push -u origin <branch>`.

## The commit has the wrong author

The skill uses the repository's configured user unless `commit.authorName` /
`commit.authorEmail` are set. To fix an already-pushed commit, amend and force
push — only safe if nobody else has pushed to the branch:

```bash
git -c user.name="Name" -c user.email="email@example.com" commit --amend --no-edit
git push --force-with-lease
```

## The description mentions an agent co-author

It should not — `commit.includeCoAuthor` defaults to `false`. If a trailer was
added by habit, remove it:

```bash
git commit --amend --no-edit   # after editing the message to drop the trailer
```

## The temporary worktree is stuck

```bash
git worktree list                 # see what is registered
git worktree remove <path>        # remove a clean one
git worktree remove --force <path>  # discard local changes in that worktree
```

Removing the worktree does not delete the branch — the remote branch carries
the MR.
