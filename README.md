# agent-skills

Reusable agent skills, published to Claude Code, Codex and Puku CLI from one
repository.

## Skills

| Skill | What it does |
|---|---|
| [`ship-change`](ship-change/) | Implement a change end to end: commit on a branch, push, open a merge request or pull request against the base branch, and file a Jira ticket on a board in a sprint. Auto-detects GitHub vs GitLab and uses `gh` or `glab` accordingly; uses `acli` for all Jira work. |
| [`fix-ci`](fix-ci/) | Work out why a pipeline is red and fix it. Reads the first error rather than the tail of the log, classifies the failure as a bug, a flaky test, an environment problem, a pipeline problem or a security finding, reproduces it in an isolated worktree, and pushes the fix. |
| [`ship-release`](ship-release/) | Cut a release: derive the next version from the commits since the last tag, write the changelog, tag, publish to GitHub Releases or GitLab Releases, verify what was published, and announce it. |
| [`merge-pr`](merge-pr/) | Merge an approved pull request and finish the loop. Verifies the checks are green and that the approval is not stale, checks for unresolved conversations and conflicts, merges with the repository's own strategy, deletes the branch, closes the linked Jira ticket, and comments the outcome on the PR. |

All four auto-detect GitHub vs GitLab. `fix-ci`, `ship-release` and
`merge-pr` share a common `_shared/` library for forge access, so the same
codebase can be driven from either forge.

## Installation

The repository is a plugin that publishes the same skills to three CLIs. Each
skill lives in its own directory at the repo root; every CLI reads them from
there.

```text
agent-skills/
├── ship-change/                    shared skill payload, read by all three CLIs
├── fix-ci/                         shared skill payload, read by all three CLIs
├── ship-release/                   shared skill payload, read by all three CLIs
├── merge-pr/                       shared skill payload, read by all three CLIs
├── _shared/                        common forge library used by the skills
├── .claude-plugin/                 Claude Code manifest + marketplace
├── .puku-plugin/                   Puku CLI manifest + marketplace
├── .codex-plugin/                  Codex manifest
└── .agents/plugins/                Codex marketplace
```

| CLI | Manifest | Marketplace |
|---|---|---|
| Claude Code | `.claude-plugin/plugin.json` | `.claude-plugin/marketplace.json` |
| Puku CLI | `.puku-plugin/plugin.json` | `.puku-plugin/marketplace.json` |
| Codex | `.codex-plugin/plugin.json` | `.agents/plugins/marketplace.json` |

```bash
# Claude Code
claude plugin marketplace add raihankhan/agent-skills
claude plugin install raihan-skills@raihan-skills

# Puku CLI
puku-cli plugin marketplace add raihankhan/agent-skills
puku-cli plugin install raihan-skills@raihan-skills

# Codex
codex plugin marketplace add raihankhan/agent-skills
codex plugin install raihan-skills@raihan-skills
```

Or install a single skill by copying it into the directory your agent reads:

```bash
cp -R ship-change ~/.claude/skills/
```

The skills that use `_shared/` need it alongside them:

```bash
cp -R ship-change fix-ci ship-release merge-pr _shared ~/.claude/skills/
```

Validate the manifests before publishing:

```bash
claude plugin validate .
puku-cli plugin validate .
```

## Configuration

The shipped `ship-change/defaults.json` contains only generic values — no
board URL, no email, nothing that identifies a site. It is read-only.

Your own settings live in a separate file outside the skill directory, so they
survive plugin updates and are never published. On the first run the skill
asks for the Jira board URL, the assignee and the base branch, then saves
them:

```bash
python3 ship-change/scripts/config.py --show-paths
```

The path is resolved from whichever agent is running — `$CLAUDE_CONFIG_DIR`,
`$CODEX_HOME` or `$PUKU_CONFIG_DIR`, falling back to
`~/.claude/skills/ship-change/config.json`.

To change a setting later:

```bash
python3 ship-change/scripts/config.py --save git.targetBranch=main
```

See [`ship-change/references/configuration.md`](ship-change/references/configuration.md)
for the full model.

The other three skills need no configuration — they read everything from the
repository and the forge.

## Requirements

| Tool | Needed for |
|---|---|
| `git` | Everything |
| `gh` | Pull requests on GitHub |
| `glab` | Merge requests on GitLab |
| `acli` | Jira — https://github.com/atlassian/acli |

## License

See [LICENSE](LICENSE).
