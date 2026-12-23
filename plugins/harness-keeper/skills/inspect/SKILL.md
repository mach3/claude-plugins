---
name: inspect
description: Run harness-keeper's inferential checks on the project's Claude Code harness (CLAUDE.md and its imports, AGENTS.md, .claude/ settings, skills, commands, agents and hooks) and summarize one report that also holds lint's findings. Read-only subagents judge contradictions, dangling references, missing preconditions, rules without a reason, patchwork, bulk, prose a script or hook should carry, mismatched descriptions and tool lists, overlapping skills, drifted copies, stale frameworks and conventions, and permission and hook gaps, and suggest fixes that remove before they add. Use when the user says "/harness-keeper:inspect", "inspect the harness", "review CLAUDE.md and the skills in depth" or "what in .claude can be cut"; do not use to apply the fixes, or for lint's deterministic checks alone.
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/inspection.py:*), Read, Write
---

# Inspect

Prepare the units, have one `harness-keeper:inspector` judge each, check the replies, and write one report. This skill changes nothing in the harness: the judges can only read, and the only files you write are the reply files under the run directory.

Run each `python3` command in this skill exactly as written, as a Bash call of its own, with no variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a permission prompt in later turns.

## 1. Prepare

Pass the session's scratchpad directory as an absolute path:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/inspection.py prepare <scratchpad>
```

It runs lint's checks and prints `{"run", "units": [{"unit", "prompt", "result"}]}`. On exit 2, report stderr as the cause and stop.

## 2. Judge

Read every `prompt` file. Then launch one Agent call per unit, all in one message, in the foreground (`run_in_background: false`): `subagent_type` `harness-keeper:inspector`, and the prompt file's whole text as the prompt. Add nothing to it; the judges must not learn what you expect.

For each reply, take its fenced `json` block and write it with the Write tool to that unit's `result` path, unchanged: do not fix, reformat or summarize it. When a reply has no JSON block, write nothing for that unit.

## 3. Check

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/inspection.py check <run>
```

It prints each unit's `status` and `problems`. For each unit with `problems` or `missing`, launch one new inspector, once, with the unit's prompt followed by a section `## Your previous reply` holding the reply (when there was one) and `## Problems to fix` listing the problems, and write its JSON block to the same `result` path. Launch all of these in one message. Do not send a unit back a second time: what still fails is dropped in step 4.

## 4. Finish

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/inspection.py finish <run>
```

It writes one report holding lint's and inspect's findings and prints `{"json", "markdown", "counts", "dropped", "failed_units", "changed_files"}`.

- **Exit 0 or 1**: the report was written; 1 means it shows at least one `error` finding. Go on.
- **Exit 2**: no report was written. Report stderr as the cause and stop. Do not read an older report in its place.

## 5. Summarize

Read the Markdown report at the `markdown` path. Report in this order:

1. The counts by severity, and the number of `ablate` candidates.
2. The checks that did not run (`skipped`), each with its reason, so that a check that did not run is never read as "no problems". Name the `failed_units`.
3. Every `error` and `warning` finding: its check, title, location and suggestion, grouped by severity.
4. The `ablate` candidates in one line each: rules that reading alone cannot show are safe to remove.
5. The number of `info` findings, listed only when the user asks.
6. `dropped`: how many judged findings were thrown away because their quotes did not match the files, repeated what lint found, or broke the format.
7. `changed_files`: files that changed while the run was going. lint's findings on them may be stale.
8. The path of the report, and the stderr line suggesting a `.gitignore` entry when the script printed one.

Do not fix anything, and do not propose edits beyond each finding's suggestion. Fixing is the user's decision.
