# CLI reference

The scripts are thin wrappers. This is what they call, and what each wrapper
adds on top.

## `scripts/detect_host.py`

Resolves the host in this order:

1. `--host` (skips remote inspection entirely)
2. the `origin` remote URL of the repository (`--repo` to point elsewhere)
3. `--remote <name>` to inspect a different remote

It parses both remote URL forms:

- SCP-like: `git@host:path/to/repo.git`
- standard URL: `ssh://git@host:port/path`, `https://host/path`

SSH aliases are resolved through `~/.ssh/config`: a `Host <alias>` block's
`Hostname` value is the real host. This matters because a common setup is
`git@gitlab-devops:group/project.git` where `gitlab-devops` resolves to
`gitlab.com` — the alias name alone says nothing about the provider.

Classification:

| Resolved host | Provider | CLI |
|---|---|---|
| `github.com`, `www.github.com`, `api.github.com` | `github` | `gh` |
| `gitlab.com`, `www.gitlab.com` | `gitlab` | `glab` |
| Contains `github` | `github` | `gh` |
| Contains `gitlab` | `gitlab` | `glab` |
| Anything else | `unknown` | — |

### Output

```json
{
  "remoteUrl": "git@gitlab-devops:group/project.git",
  "host": "gitlab-devops",
  "resolvedHost": "gitlab.com",
  "path": "group/project",
  "provider": "gitlab",
  "cli": "glab",
  "cliAvailable": true,
  "cliAuthenticated": true,
  "authenticated": true
}
```

`cliAvailable` is `which <cli>`. `cliAuthenticated` runs `<cli> auth status`
and matches the resolved host — for `glab` it also retries with
`GITLAB_HOST=<host>` set, since `glab` scopes its credentials per host.

Note that both `gh auth status` and `glab auth status` write to **stderr**, so
the scripts combine stdout and stderr before matching.

### Flags

| Flag | Effect |
|---|---|
| `--repo PATH` | Repository to inspect. Default: the current directory |
| `--remote NAME` | Remote to inspect. Default: `origin` |
| `--host HOST` | Force a host, skipping remote inspection |
| `--provider github\|gitlab` | Force a provider. Requires `--host` |

## `scripts/create_mr.py`

Builds the provider-correct command and runs it.

### GitHub (`gh pr create`)

```
gh pr create --title T --body-file F --base B --head S
             [--repo R] [--draft] [--label L]... [--reviewer V]...
             [--milestone M]
```

### GitLab (`glab mr create`)

```
glab mr create --title T --description-file F --source-branch S
               --target-branch B
               [--repo R] [--draft] [--label L]... [--reviewer V]...
               [--milestone M] [--remove-source-branch] [--squash-before-merge]
               [--signoff] [--auto-merge]
```

### Flags

| Flag | Effect |
|---|---|
| `--title T` | Required. MR/PR title |
| `--body-file F` | Required. File holding the description |
| `--source-branch S` | Required. Head branch |
| `--target-branch B` | Base branch. Empty resolves `develop` → `main` → `master` |
| `--repo R` | `host/project/repo`. Empty uses the current repository |
| `--provider` / `--host` | Override host detection |
| `--draft` | Create as a draft |
| `--auto-merge` | GitLab only |
| `--remove-source-branch` | GitLab only |
| `--squash` | GitLab only — `--squash-before-merge` |
| `--signoff` | GitLab only |
| `--label L` | Repeatable |
| `--reviewer V` | Repeatable |
| `--milestone M` | Milestone title |
| `--dry-run` | Print the resolved command as JSON without running it |

### Output

```json
{
  "provider": "gitlab",
  "url": "https://gitlab.com/group/project/-/merge_requests/248",
  "output": "..."
}
```

The URL is extracted from the CLI's output. If the CLI exits non-zero, its
output goes to stderr and the script exits 1.

## `scripts/create_jira_ticket.py`

Creates the work item with `acli jira workitem create --from-json <file>`.

### Sprint resolution

`--sprint` accepts three forms:

| Value | Behaviour |
|---|---|
| `active` | `acli jira board list-sprints --id <boardId> --json`, then the sprint whose `state` is `active` |
| `19412` | Used directly as a sprint id |
| `PE Sprint 23` | Matched against the board's sprint names (case-insensitive) |

If no sprint can be resolved, the script exits 1 with the reason on stderr and
creates nothing.

### The payload schema

The JSON file is read by `acli jira workitem create --from-json`, and its
schema is the one printed by `acli jira workitem create --generate-json`. Two
names differ from what you would guess:

| Field | Not |
|---|---|
| `summary` | `title` |
| `type` | `issueType` |

And `description` must be **Atlassian Document Format**, not a plain string.
The script wraps the text in a paragraph for you. Passing a plain string
fails with `json: 'description' field must be in Atlassian Document Format
(ADF)`.

There is no `--site` flag on `acli jira workitem create` — the site comes from
the authenticated acli config.

### The sprint field

Sprint membership is set **only at creation time**, through
`additionalAttributes.customfield_10020`:

```json
{
  "projectKey": "PE",
  "type": "Task",
  "summary": "...",
  "description": { "version": 1, "type": "doc", "content": [] },
  "assignee": "rkhan@cpaxtra.co.th",
  "additionalAttributes": {
    "customfield_10020": 19412
  }
}
```

`acli jira workitem edit` cannot do it — the edit schema exposes no sprint
key, and passing `additionalAttributes` there is rejected as an unknown field.
If a ticket comes back without a sprint, delete it and recreate it.

### Verifying the sprint

`customfield_10020` is **not** part of the default field set, so a plain
`acli jira workitem view PE-1221` shows nothing for it — it is easy to
mistake that for "the sprint did not stick". Request the field explicitly:

```bash
acli jira workitem view PE-1221 --fields customfield_10020 --json
```

The script does this automatically after creating the ticket and reports
`sprintVerified`. Pass `--no-verify` to skip the check.

`acli jira sprint list-workitems` is **not** a reliable verification method:
newly created items do not appear in its output until the board cache catches
up, so a ticket that is genuinely in the sprint can look absent.

### Flags

| Flag | Effect |
|---|---|
| `--project-key K` | Required. Jira project key |
| `--board-id N` | Required. Used to resolve the sprint |
| `--title T` | Required. Ticket title |
| `--description D` | Ticket body (plain text; converted to ADF) |
| `--issue-type T` | Default `Task` |
| `--assignee E` | Jira email, or `@me` |
| `--label L` | Repeatable |
| `--sprint S` | `active`, a sprint id, or a sprint name. Default `active` |
| `--site S` | Atlassian site. Cross-checked against the board; warns on mismatch |
| `--no-verify` | Skip the sprint membership check |
| `--dry-run` | Print the resolved payload as JSON without creating anything |

### Output

```json
{
  "key": "PE-1216",
  "url": "https://makroo2o.atlassian.net/browse/PE-1216",
  "sprintId": 19412,
  "sprint": "PE Sprint 23",
  "output": "...",
  "sprintVerified": true
}
```

## Useful raw commands

```bash
acli jira board list-sprints --id 2122 --state active --json
acli jira project view --key PE
acli jira board view --id 2122
acli jira sprint list-workitems --sprint 19412 --board 2122
acli jira workitem view PE-1216
```
