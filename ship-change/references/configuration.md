# Configuration reference

`config.json` sits next to `SKILL.md`. It is plain JSON with two concessions
to the format:

- keys beginning with `$comment` hold documentation and are stripped when the
  file is loaded, so they never leak into downstream tooling;
- `jira.boardUrl` is the single source of truth for the board. When it is set,
  `jira.site`, `jira.projectKey` and `jira.boardId` are derived from it and
  overwrite their stored values.

## Loading and overriding

```bash
python3 scripts/config.py                          # print the resolved config
python3 scripts/config.py --print-missing-only     # just the missing keys
python3 scripts/config.py --set jira.boardUrl=<url> # override one value
python3 scripts/config.py --set git.targetBranch=main --set jira.draft=false
```

`--set` is repeatable and takes `KEY.PATH=VALUE`. Values are coerced to the
most natural JSON type: `true`/`false` become booleans, `null`/`none`/empty
become `null`, numeric strings become numbers, and a value starting with `[`
or `{` is parsed as JSON.

`--board-url <url>` is a shortcut for `--set jira.boardUrl=<url>` that also
runs the derivation immediately.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Configuration resolved; every required key has a value |
| 1 | One or more required keys are empty; they are listed under `_missing` |
| 2 | Unreadable config file, or a malformed `--set` argument |

The resolved output carries two extra keys: `_missing` (list of empty required
keys) and `_configPath` (absolute path to the file that was read).

## Required keys

These three must have a non-empty value before the workflow can run. If any is
missing, ask the user.

| Key | Why |
|---|---|
| `jira.boardUrl` | Identifies the board; project key, board id and site are derived from it |
| `jira.assigneeEmail` | The ticket has to be assigned to someone; `@me` means the authenticated acli user |
| `git.targetBranch` | The merge request needs a base branch |

## Full schema

### `jira`

| Key | Default | Notes |
|---|---|---|
| `boardUrl` | `""` | The canonical board identifier. Empty means "ask the user" |
| `site` | `makroo2o.atlassian.net` | Derived from the board URL when one is set |
| `projectKey` | `PE` | Derived from the board URL when one is set |
| `boardId` | `2122` | Derived from the board URL when one is set |
| `issueType` | `Task` | Jira issue type for the created work item |
| `sprint` | `active` | `active` resolves the in-flight sprint at run time; a number pins a sprint id; a name pins a specific sprint |
| `assigneeEmail` | `rkhan@cpaxtra.co.th` | Assignee by Jira email. `@me` = the authenticated user |
| `labels` | `[]` | Labels applied to the created ticket |

### `git`

| Key | Default | Notes |
|---|---|---|
| `targetBranch` | `develop` | The base branch for the merge request |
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

## Board URL shapes

Both of these parse to the same result:

```
https://makroo2o.atlassian.net/jira/software/projects/PE/boards/2122
https://makroo2o.atlassian.net/jira/software/board/2122
```

→ site `makroo2o.atlassian.net`, project key `PE`, board id `2122`.

The parser also tolerates trailing path segments after the board id.
