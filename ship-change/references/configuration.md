# Configuration reference

The skill resolves configuration from two files:

| File | Location | Written by |
|---|---|---|
| `defaults.json` | Next to `SKILL.md`, inside the skill directory | The repository. **Read-only at run time** |
| user config | `<agent home>/skills/ship-change/config.json` | `scripts/config.py --save` |

The shipped defaults contain no site-specific data — every value that would
identify a board, a person or a project is empty. Your own values are written
to the user config file, which lives outside the skill directory so it
survives plugin updates and is never published.

## Where the user config lives

Resolved at run time from the environment of whichever agent is running. An
explicitly set environment variable always wins — it is the agent's own
override and it is unambiguous:

```text
1. $CLAUDE_CONFIG_DIR/skills/ship-change/config.json
2. $CODEX_HOME/skills/ship-change/config.json
3. ~/.claude/skills/ship-change/config.json
4. ~/.codex/skills/ship-change/config.json
5. ~/.puku-cli/skills/ship-change/config.json
6. ~/.config/ship-change/config.json
```

Without an environment variable, the first agent home that exists on disk is
used. `CLAUDE_CONFIG_DIR` is the documented Claude Code override (`~/.claude`
by default); `CODEX_HOME` is the Codex equivalent. Puku CLI has no
environment override, so it resolves to `~/.puku-cli/skills` on its own.

Check where it resolves to:

```bash
python3 scripts/config.py --show-paths
```

```json
{
  "defaultsPath": "/path/to/ship-change/defaults.json",
  "userConfigPath": "/home/u/.claude/skills/ship-change/config.json",
  "userConfigExists": false
}
```

## Reading

```bash
python3 scripts/config.py                          # print the resolved config
python3 scripts/config.py --print-missing-only     # just the missing keys
python3 scripts/config.py --set git.targetBranch=main   # override, this run only
python3 scripts/config.py --board-url <url>        # shortcut for jira.boardUrl
```

`--set` is repeatable and takes `KEY.PATH=VALUE`. Values are coerced to the
most natural JSON type: `true`/`false` become booleans, `null`/`none`/empty
become `null`, numeric strings become numbers, and a value starting with `[`
or `{` is parsed as JSON.

`--set` is **ephemeral** — it changes nothing on disk. Use `--save` for that.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Configuration resolved; every required key has a value |
| 1 | One or more required keys are empty; they are listed under `_missing` |
| 2 | Unreadable config file, or a malformed argument |

The resolved output carries four extra keys: `_missing` (list of empty
required keys), `_configPath` (the shipped defaults that were read),
`_userConfigPath` and `_userConfigExists`.

## Writing

```bash
python3 scripts/config.py --save jira.boardUrl=<url>
python3 scripts/config.py --save jira.boardUrl=<url> --save jira.assigneeEmail=<email>
python3 scripts/config.py --unset git.targetBranch
python3 scripts/config.py --reset
```

`--save` is repeatable. Values are merged into the existing user config, so
unrelated keys survive. The file is written atomically (temp file plus
rename) with owner-only permissions, so a half-written file is never left
behind and the contents are not world-readable.

`--reset` deletes the user config file entirely, returning the skill to its
shipped defaults.

### What to save

Save `jira.boardUrl` only. The derived values — `jira.site`,
`jira.projectKey`, `jira.boardId` — are computed from it at read time and
always reflect the saved URL. Saving them separately only creates the chance
of them disagreeing.

## Required keys

These three must have a non-empty value before the workflow can run. If any is
missing, the agent asks the user.

| Key | Why | How it is resolved |
|---|---|---|
| `jira.boardUrl` | Identifies the board | Asked |
| `jira.assigneeEmail` | The ticket has to be assigned to someone | Asked, with `@me` offered |
| `git.targetBranch` | The merge request needs a base branch | Detected from the remote, then confirmed |

## Full schema

### `jira`

| Key | Default | Notes |
|---|---|---|
| `boardUrl` | `""` | The canonical board identifier. Empty means "ask the user" |
| `site` | `""` | Derived from the board URL when one is set |
| `projectKey` | `""` | Derived from the board URL when one is set |
| `boardId` | `""` | Derived from the board URL when one is set |
| `issueType` | `Task` | Jira issue type for the created work item |
| `sprint` | `active` | `active` resolves the in-flight sprint at run time; a number pins a sprint id; a name pins a specific sprint |
| `assigneeEmail` | `""` | Assignee by Jira email. `@me` = the authenticated user |
| `labels` | `[]` | Labels applied to the created ticket |

### `git`

| Key | Default | Notes |
|---|---|---|
| `targetBranch` | `""` | The base branch for the merge request. Empty means "detect it" |
| `detectBaseBranch` | `true` | When true and `targetBranch` is empty, resolve `develop` → `main` → `master` from the remote |
| `branchPrefix` | `feature/` | Used when inventing a branch name. Match the repo's existing style over this |
| `removeSourceBranchOnMerge` | `true` | Passed to `glab mr create` as `--remove-source-branch` (GitHub has no equivalent; GitHub deletes the branch on merge by default) |
| `draft` | `false` | Creates the MR/PR as a draft |

### `mr`

| Key | Default | Notes |
|---|---|---|
| `labels` | `[]` | Applied to the MR/PR when the host supports them |
| `reviewers` | `[]` | Reviewer usernames |
| `milestone` | `""` | Milestone title |
| `autoMerge` | `false` | GitLab only — `glab mr create --auto-merge` |

### `commit`

| Key | Default | Notes |
|---|---|---|
| `authorName` | `""` | Empty keeps the repository's configured user |
| `authorEmail` | `""` | Empty keeps the repository's configured user |
| `includeCoAuthor` | `false` | Never inject an agent co-author trailer unless the user explicitly asks for one |

### `verification`

| Key | Default | Notes |
|---|---|---|
| `install` | `[]` | Dependency install command(s) |
| `build` | `[]` | Build command(s) |
| `test` | `[]` | Test command(s) |
| `lint` | `[]` | Lint command(s) |

Each is a list. An empty list means "skip this step". Prefer the project's own
declared commands (Makefile targets, npm scripts, CI config) over these.

## `$comment` keys

Keys beginning with `$comment` hold documentation. They are stripped when the
config is loaded, so they never reach downstream scripts, and they are never
written to the user config file.

## Board URL shapes

Both of these parse to the same result:

```
https://example.atlassian.net/jira/software/projects/AB/boards/1234
https://example.atlassian.net/jira/software/board/1234
```

→ site `example.atlassian.net`, project key `AB`, board id `1234`.

The parser also tolerates trailing path segments after the board id.
