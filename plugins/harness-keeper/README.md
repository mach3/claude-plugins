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

v1 is in progress. This version has `lint`. `inspect` and `audit` follow; the design is in [#42](https://github.com/mach3/claude-plugins/issues/42), and the plan in [#51](https://github.com/mach3/claude-plugins/issues/51).

## Skills

### `/harness-keeper:lint`

Runs the deterministic checks on the project layer and summarizes the report. It never changes the harness and runs no project command: the only program it starts is git, for read-only calls. It reads `~/.claude` (or `$CLAUDE_CONFIG_DIR`) only for the local transcripts M1 counts and the user-level skill names S5 resolves, and refuses to run when the project's `.claude/` is that directory.

| Checks | What they find |
|---|---|
| S1–S5 | JSON that does not parse; settings that do not match the bundled schema; broken skill, agent and command frontmatter; missing `@` imports and links; `/` references the project layer cannot resolve |
| D1–D3 | `npm run`/`make` targets the project does not define; paths in code that do not exist; commands of another package manager than the lockfile's |
| P1, P2, P5–P7 | Overly broad allows; duplicate, covered or conflicting rules; a tracked `settings.local.json`; personal absolute paths in shared settings; hook scripts that do not exist and matchers that do not compile |
| M1–M3 | MCP servers never called in at least 10 local sessions since `.mcp.json` last changed (skipped, never "unused", with fewer sessions or unreadable transcripts); disabled or stale server names; literal secrets in `env` and `headers` |
| C13 | Similar paragraphs across skills, as `info` candidates for `inspect` to judge |

Commands and paths are read from code spans and shell code blocks only. A rule that cannot judge a case stays silent: for example, a hook command that runs through a shell, or a path whose first directory does not exist.

`scripts/lint.py` takes no arguments and exits 0 when the report has no `error` finding, 1 when it has one, and 2 when no report was written.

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
| `scripts/lint.py` | Runs the checks in `scripts/lint_checks/` and writes a `lint` report |

The plugin's PreToolUse hook lets a skill run its own scripts without a permission prompt in later turns.

## Settings schema

S2 checks settings against `schemas/claude-code-settings.json`, a copy of SchemaStore's schema (source and date in `schemas/NOTICE`). An unknown key is only a `warning`, since Claude Code may be newer than the copy. To refresh it, download the schema again, update the date and hash in `schemas/NOTICE`, and run the tests:

```sh
curl -sSL -o plugins/harness-keeper/schemas/claude-code-settings.json https://www.schemastore.org/claude-code-settings.json
```

## License

MIT
