---
name: lint
description: Run harness-keeper's deterministic checks on the project's Claude Code harness (CLAUDE.md and its imports, AGENTS.md, .claude/ settings, skills, commands, agents and hooks, .mcp.json) and summarize the report. It finds JSON and frontmatter that do not parse, settings that do not match the schema, missing imports, links, scripts, paths and hook scripts, overly broad or conflicting permission rules, personal settings shared through git, MCP servers never called, and literal secrets. Read-only apart from writing the report; runs no project command. Use when the user says "/harness-keeper:lint", "lint the harness", "check CLAUDE.md and settings for problems" or "is anything broken in .claude"; do not use to fix the findings or for the inferential checks of inspect.
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/lint.py:*)
---

# Lint

Run the checks, then tell the user what the report found. This skill changes nothing in the harness.

Run the `python3` command in this skill exactly as written, as a Bash call of its own, with no variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a permission prompt in later turns.

## 1. Run

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/lint.py
```

It lints the project layer of the current directory's git toplevel and writes one report. stdout is `{"json", "markdown", "counts": {"error", "warning", "info"}}`.

- **Exit 0 or 1**: the report was written; 1 means it has at least one `error` finding. Go on.
- **Exit 2**: no report was written. Report stderr as the cause and stop. Do not read an older report in its place.

## 2. Summarize

Read the Markdown report at the `markdown` path. Report in this order:

1. The counts by severity.
2. The checks that did not run (`skipped`), each with its reason, so that a check that did not run is never read as "no problems".
3. Every `error` and `warning` finding: its check, title, location and suggestion, grouped by severity.
4. The number of `info` findings, with one line on what they are (S5 references the project layer cannot resolve, and C13 similar paragraphs for `inspect` to judge). List them only when the user asks.
5. The path of the report, and the stderr line suggesting a `.gitignore` entry when the script printed one.

Do not fix anything, and do not propose edits beyond each finding's suggestion. Fixing is the user's decision.
