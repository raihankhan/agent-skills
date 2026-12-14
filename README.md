# agent-skills

Reusable agent skills.

## Skills

| Skill | What it does |
|---|---|
| [`ship-change`](ship-change/) | Implement a change end to end: commit on a branch, push, open a merge request or pull request against the base branch, and file a Jira ticket on a board in a sprint. Auto-detects GitHub vs GitLab and uses `gh` or `glab` accordingly; uses `acli` for all Jira work. |

## Installing

Copy the skill directory into wherever your agent loads skills from — for
Claude Code that is `~/.claude/skills/`, or a `.claude/skills/` folder inside
the repository you are working in.

```bash
cp -R ship-change ~/.claude/skills/
```

## Configuration

`ship-change` reads its defaults from `ship-change/config.json`. The Jira
board URL is intentionally left empty there, so the skill asks for it once on
the first run and then uses the value you set.
