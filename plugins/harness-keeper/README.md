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

v1 is in progress. This version has `lint`, `inspect` and `audit`; `ablate` and `probe` are not available yet. The design is in [#42](https://github.com/mach3/claude-plugins/issues/42), and the plan in [#51](https://github.com/mach3/claude-plugins/issues/51).

## Skills

### `/harness-keeper:lint`

Runs the deterministic checks on the project layer and summarizes the report. It never changes the harness and runs no project command: the only program it starts is git, for read-only calls. It reads `~/.claude` (or `$CLAUDE_CONFIG_DIR`) only for the local transcripts M1 counts and the user-level skill names S5 resolves, and refuses to run when the project's `.claude/` is that directory.

| Checks | What they find |
|---|---|
| S1–S5 | JSON that does not parse; settings that do not match the bundled schema; broken skill, agent and command frontmatter; missing `@` imports and links; `/` references the project layer cannot resolve |
| D1–D3 | scripts and `make` targets the project does not define, unless the command runs without one (`npm start` with a `server.js`, a `yarn run` or `bun run` binary in `node_modules/.bin`); paths in code that do not exist; commands of another package manager than the lockfile's |
| P1, P2, P5–P7 | Overly broad allows; duplicate, covered or conflicting rules; a tracked `settings.local.json`; personal absolute paths in shared settings; hook scripts that do not exist and matchers that do not compile |
| M1–M3 | MCP servers never called in at least 10 local sessions since `.mcp.json` last changed (skipped, never "unused", with fewer sessions or unreadable transcripts); disabled or stale server names; literal secrets, including the default in `${VAR:-default}`, in the `env` and `headers` of `.mcp.json` and the `env` of settings (`error`; a `warning` in `settings.local.json`) |
| C13 | Similar paragraphs across skills, as `info` candidates for `inspect` to judge |

Commands and paths are read from code spans and shell code blocks only. A rule that cannot judge a case stays silent: for example, a hook command that runs through a shell, or a path whose first directory does not exist. `yarn run` and `bun run` are not judged before `node_modules/.bin` exists. `make` is judged against the Makefiles from the Markdown file's directory up to the root, or the one `-C` names, and not at all with `-f`.

S1, S2, P6 and M3 never quote a value, since it can be a secret: S1 gives the line, and the others the key with list positions counted from 0, such as `permissions.allow[3]`. P1, P2 and P7 quote the whole setting, with only known token formats redacted.

`scripts/lint.py` takes no arguments and exits 0 when the report has no `error` finding, 1 when it has one, and 2 when no report was written.

### `/harness-keeper:inspect`

Runs lint's checks, then has read-only subagents judge the harness, and writes one report holding both. The judges are the plugin's `inspector` agent, which has only Read, Grep and Glob, so the harness cannot change through them; their findings quote the lines they rest on, and `scripts/inspection.py` throws away any quote that does not occur in its file word for word.

| Checks | What they find |
|---|---|
| C1–C9 | Per file: contradictions, dangling references, missing preconditions, examples that break the rules, rules without a reason, patchwork from retrospectives, bulk that belongs elsewhere; over-emphasis (C7) and text the code already says (C9) as `ablate` candidates |
| C18–C22 | Per file: processing a script should do, prose a hook or permission already enforces, rules stacked on one failure in git history, just-in-case rules (`ablate` candidates), confirmations for reversible actions |
| C10–C15, C23 | Across files: descriptions and tool lists that do not match the body, conflicts with CLAUDE.md or settings, lint's C13 candidates confirmed or rejected, overlapping skills, hand-offs without a format, old and new versions side by side |
| D4, D5, P3, P4, P8 | Frameworks and conventions the code does not use, allows for unused commands, allows that bypass a deny, hooks that fail open |

Severity and kind are fixed per check, not chosen by the judge. Each finding's `origin` names the commit that introduced its first quote and the pull request that merged it, or is `null` when git cannot trace it. Suggestions try `remove`, `merge`, `move` or `scriptify` and `rewrite` before `add`, and every `add` says why nothing smaller works.

`scripts/inspection.py` runs in three steps: `prepare DIR` writes a run directory with one prompt per unit, `check RUN` validates the judges' replies so a unit can be sent back once, and `finish RUN` writes the report. `finish` exits 0 when the report shows no `error` finding, 1 when it shows one, and 2 when no report was written.

### `/harness-keeper:audit`

Runs inspect (which runs lint's checks), groups the findings that one change fixes, and writes one report with those groups. Then it shows every issue draft in full and asks once whether to file them all; nothing is filed without that answer. It never changes the harness. Besides git, the only program the scripts start is gh, for read-only calls; the issues are created by the skill itself, one `gh api` call per draft, so the user's own permission rules apply to them.

How it files depends on the project:

| Mode | When | What happens |
|---|---|---|
| `github` | `origin` is on github.com and gh can read its open issues | Drafts are filed as issues in that repository after approval |
| `files` | No git, no `origin`, or another host (GitHub Enterprise included) | Drafts are written as Markdown only |
| `disabled` | `origin` is on github.com but gh is missing or fails, or the drafts cannot be written | No drafts; the report is still written, with the reason |

It never files `ablate` candidates, rejected findings, findings on files git does not track (outside git: on `settings.local.json` or `CLAUDE.local.md`), or a finding whose ID an open issue already carries. Only issues opened by the repository's owner, members or collaborators count; an issue holding a finding of the same check on the same files under another ID is shown next to the draft, not skipped.

Each issue body ends with its findings as JSON, in a collapsed block:

````markdown
<details>
<summary>harness-keeper findings</summary>

```json
{"schema_version":1,"producer":"audit","generated_at":"...","plugin_commit":"...","repo":{"head":"...","dirty":false},"findings":[...]}
```

</details>
````

The JSON is one line, with `<`, `>`, `&` and `` ` `` escaped, so the block cannot be broken by a quote. A body longer than GitHub's 65,536 characters is split into issues titled `(1/n)`, `(2/n)`; a single finding longer than that stays in the report only.

`scripts/audit.py` runs after inspection.py's `prepare` and `check`: `merge RUN` merges the findings and looks up the open issues, and `finish RUN` repairs the groups the model wrote, writes the report, and writes the drafts into `<report>.issues/` beside it (`<n>.md` for reading, and `<n>.json`, the request body for GitHub, in `github` mode). `finish` exits 0 when the report shows no `error` finding, 1 when it shows one, and 2 when no report was written.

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
| `scripts/inspection.py` | Prepares inspect's units, checks the judges' replies, and writes an `inspect` report; the checks the judges apply are in `scripts/inspect_checks.md` |
| `scripts/audit.py` | Merges an inspect run with the open GitHub issues, and writes an `audit` report and its issue drafts |

The plugin's PreToolUse hook lets a skill run its own scripts without a permission prompt in later turns.

## Settings schema

S2 checks settings against `schemas/claude-code-settings.json`, a copy of SchemaStore's schema (source and date in `schemas/NOTICE`). An unknown key is only a `warning`, since Claude Code may be newer than the copy. To refresh it, download the schema again, update the date and hash in `schemas/NOTICE`, and run the tests:

```sh
curl -sSL -o plugins/harness-keeper/schemas/claude-code-settings.json https://www.schemastore.org/claude-code-settings.json
```

## License

MIT
