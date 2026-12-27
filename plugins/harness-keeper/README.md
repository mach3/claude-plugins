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

v1 (`lint`, `inspect` and `audit`) is complete, and v2 has started with `apply` and `probe`; `ablate` is not available yet. The design is in [#42](https://github.com/mach3/claude-plugins/issues/42), and the plan in [#51](https://github.com/mach3/claude-plugins/issues/51).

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

### `/harness-keeper:probe`

Tests whether a skill can be read in more than one way. One read-only subagent writes situations for the skill, three others say independently what they would do in them, and a fifth compares the answers. The subagents are the plugin's `prober` agent, which has only Read.

| Check | What it finds |
|---|---|
| C16 | Ambiguity: lines the readers followed differently, or that left a point open which at least two of them had to fill in, when the other reading would change the result |
| C17 | Boundary: a "do not use this for …" that leaves unclear on which side a plausible situation falls |

Both are always a `warning`. Each finding quotes the lines and carries the scenario and the three answers. A difference that is only wording, comes from a fact the scenario left out, or is settled by another Markdown file of the harness is no finding (`CLAUDE.local.md` and files git ignores settle nothing, since only this checkout has them); the last two are listed as dismissed, with the reason.

**No finding is not proof that a skill is clear.** The readers are the same model and can misread a line the same way, so the report says "no ambiguity found in N scenarios", counting only the scenarios that were judged. "N assumptions left out" means that N times a reader reported filling in a point without quoting the skill's line exactly, or incompletely, so the comparer did not see it; the three readers are added up, so several can be about the same point. Scenarios differ from run to run, so the same ambiguity can also come back under another ID.

`/harness-keeper:probe` takes skills by directory name or path. Without names it takes those with uncommitted changes first, then the most recently committed. One run probes at most 10 skills, with 1 to 3 scenarios each; the report lists every skill that was not probed, with the reason. Skills that stay unchanged for long can keep missing the limit, so name them once in a while. Only `SKILL.md` files of the project are probed, not commands or agents.

Up to 5 skills share one batch of 5 subagents: one, then three at once, then one. In a check with three small skills, a batch took about 66,000 subagent tokens and three minutes. A reply that breaks the format is sent back once, which adds one subagent. The probers read copies made at the start, and a skill that changes during the run counts as not probed. `omitClaudeMd` in the `prober` agent keeps the user's `CLAUDE.md` from the readers in Claude Code 2.1.271 or later; before that, it can influence their answers.

`scripts/probe.py` runs in three steps: `prepare DIR [SKILL...]` copies the skills into a run directory, `next RUN` prints the subagents to launch now, until there is none, and `finish RUN` writes the report. `finish` exits 0 when the report shows no `error` finding, 1 when it shows one, and 2 when no report was written.

### `/harness-keeper:audit`

Runs probe on up to 10 skills, without asking, and inspect (which runs lint's checks), groups the findings that one change fixes, and writes one report with those groups. Then it shows every issue draft in full and asks once: file them all, fix the findings now with [`apply`](#harness-keeperapply), or do nothing. Nothing is filed without that answer, and the choice to fix is offered whether or not there is anything to file. It never changes the harness. Besides git, the only program the scripts start is gh, for read-only calls; the issues are created by the skill itself, one `gh api` call per draft, so the user's own permission rules apply to them.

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

`scripts/audit.py` runs after inspection.py's `prepare` and `check`: `merge RUN [PROBE_RUN]` merges the findings of both runs and looks up the open issues, and `finish RUN` repairs the groups the model wrote, writes the report, and writes the drafts into `<report>.issues/` beside it (`<n>.md` for reading, and `<n>.json`, the request body for GitHub, in `github` mode). `finish` exits 0 when the report shows no `error` finding, 1 when it shows one, and 2 when no report was written.

### `/harness-keeper:apply`

Fixes findings from a report or from an issue `audit` filed. It checks which findings still hold, plans the smallest fixes, shows them in one list and asks once, makes only the approved edits, and then checks each finding again. The edits stay uncommitted; it writes no report and changes no issue.

| Argument | Source |
|---|---|
| none, or `latest` | The newest report |
| the path of a report's `.json` | That report |
| an issue's number or URL | The findings block of that issue. Only issues in the github.com repository `origin` points to, opened by its owner, a member or a collaborator |

Each finding gets one status before anything is planned:

| Status | When | Fixed |
|---|---|---|
| `holds` | lint reports it again, or every quote `inspect` or `probe` gave is still in its file | yes |
| `changed` | Some of the quotes `inspect` or `probe` gave are gone, but every file quoted is there | yes, if the problem is still there |
| `stale` | lint no longer reports it, none of the quotes `inspect` or `probe` gave is left, or a file quoted is gone. An S2 or P6 finding from an issue is stale too when its entry moved in its list: run `audit` again | no |
| `unchecked` | lint's check could not run this time | no |
| `manual` | See below | no, the steps are shown |
| `unjudged` | A C13 candidate `inspect` has not judged | no |
| `ablate` | An `ablate` candidate | no, even on request |
| `invalid` | Malformed, altered, or about a file outside the harness | no |

These stay `manual`:

- Literal secrets (M3), and every other finding in a file that holds one. `apply` neither reads nor edits such a file. The same goes for `.mcp.json` and the settings files when they do not parse, since they cannot be checked for secrets. Once the secret is replaced, run `audit` again: `apply` does not use what `inspect` wrote about a file while it held one, as far as an M3 finding in the same report or issue shows that it did. An issue where that finding is missing or was altered can still bring in text that repeats the old secret. A secret M3 does not look for, such as one in a server's `args`, is not covered.
- A tracked `settings.local.json` (P5), which has to be untracked with git.

A fix can edit only harness files, including a file in the project that one of them is a symlink to, and create files only under `.claude/`. For files that can change what Claude Code may run (settings, `.mcp.json`, hook and skill scripts, scripts and `package.json` files `CLAUDE.md` imports, and the frontmatter and load-time commands of skills, commands and agents), the question shows the exact lines. Files git cannot restore (untracked, with uncommitted changes, or outside git) are copied before the question to a backup directory in the session's scratchpad, which is temporary. When a file changes before a revised plan is accepted, the new text goes to a second directory and the first copy stays.

Afterwards lint runs again for lint's findings, and one read-only `inspector` judges `inspect`'s findings without being told what changed. For `probe`'s findings, three new readers get the same scenario and the skill as it is now, and then one comparer says whether the point is still there. Each approved finding ends as `gone`, `remains` or `unchecked`; what remains is corrected once, and so is JSON the edits left unparsable. Problems lint shows only since the edits, and files changed outside the plan, are reported but not touched. For a lint finding, `gone` means that lint no longer reports it. For a `probe` finding, it means that in that one situation the new readers no longer differ on the point or have to fill it in, or that a harness file now settles it; three readers can also agree by chance, and the reason names the assumptions left out, if any.

`scripts/apply.py` runs in three steps: `prepare DIR SOURCE` classifies the findings into a run directory, `plan RUN` checks the planned fixes and makes the backups, and `verify RUN N...` judges the approved fixes. Each exits 0, or 2 when it could not run. It never edits the harness, and besides git it starts only gh, for one read-only call.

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
| `scripts/inspection.py` | Prepares inspect's units, checks the judges' replies, and writes an `inspect` report; `scripts/inspect_checks.md` holds the checks the judges apply, each with its unit, severity and other properties |
| `scripts/probe.py` | Copies the skills to probe, builds each prober's prompt, checks the replies, and writes a `probe` report; the probers' instructions are in `scripts/probe_prompts.md` |
| `scripts/audit.py` | Merges an inspect run and a probe run with the open GitHub issues, and writes an `audit` report and its issue drafts |
| `scripts/apply.py` | Checks which findings of a report or issue still hold, checks the planned fixes and backs files up, and judges the findings again after the edits |

The plugin's PreToolUse hook lets a skill run its own scripts without a permission prompt in later turns.

## Settings schema

S2 checks settings against `schemas/claude-code-settings.json`, a copy of SchemaStore's schema (source and date in `schemas/NOTICE`). An unknown key is only a `warning`, since Claude Code may be newer than the copy. To refresh it, download the schema again, update the date and hash in `schemas/NOTICE`, and run the tests:

```sh
curl -sSL -o plugins/harness-keeper/schemas/claude-code-settings.json https://www.schemastore.org/claude-code-settings.json
```

## License

MIT
