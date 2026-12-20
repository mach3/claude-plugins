# harness-keeper

Skills that keep a project's Claude Code harness lean and correct: `CLAUDE.md` and the files it imports, `AGENTS.md`, `.claude/` (settings, skills, commands, agents, hook scripts) and `.mcp.json`. Rules get added when something fails, but nothing produces the evidence to remove them, so a harness only grows. This plugin finds what is broken, inconsistent or no longer needed, and suggests the smallest fix, preferring removal to addition.

It works on any project and depends on no other plugin.

## Install

```sh
claude plugin marketplace add mach3/claude-plugins
claude plugin install harness-keeper@mach3
```

Requires Python 3.9 or later (standard library only). git is optional: outside a git repository the reports carry no commit and go under the current directory.

## Status

v1 is in progress. This version has no skills yet, only the report they share. `lint`, `inspect` and `audit` follow; the design is in [#42](https://github.com/mach3/claude-plugins/issues/42), and the plan in [#51](https://github.com/mach3/claude-plugins/issues/51).

## Reports

Each run writes one report as a JSON and Markdown pair, named by its UTC time, under `.claude/harness-keeper/reports/` of the git toplevel. A linked worktree keeps its own reports, which go away with it. The Markdown shows, in order: summary counts, coverage (which checks ran, and why the others did not), findings by severity, `ablate` candidates, and the number of rejected candidates.

The plugin never edits `.gitignore`. When the reports directory is not ignored, it prints one line suggesting this entry:

```gitignore
.claude/harness-keeper/
```

## Scripts

| Script | What it does |
|---|---|
| `scripts/report.py` | Validates a draft report, gives each finding a stable ID, writes the pair, and finds the latest report (`write`, `latest`) |

The plugin's PreToolUse hook lets a skill run its own scripts without a permission prompt in later turns.

## License

MIT
