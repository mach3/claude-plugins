---
name: audit
description: Run all of harness-keeper's checks on the project's Claude Code harness in one pass (lint's deterministic checks and inspect's judged ones), write one report with the findings grouped by the fix they share, and, after one approval of every draft shown in full, file each group as a GitHub issue, or write the drafts as Markdown when the project is not on GitHub. The same question offers to fix the findings now with apply instead. Findings an open issue already carries are not filed again. Use when the user says "/harness-keeper:audit", "audit the harness", "check everything in .claude and file issues" or "run all the harness checks"; do not use to apply the fixes, or for lint or inspect alone.
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/inspection.py:*), Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/audit.py:*), Read, Write
---

# Audit

Run inspect's units, merge them with lint's findings, group the findings, write one report and the issue drafts, then ask once whether to file them or fix the findings now with `/harness-keeper:apply`. This skill changes nothing in the harness: the judges can only read, and the only files you write are the reply files and `groups.json` under the run directory. `ablate` (removing rules to measure what they did) and `probe` are not available in this version.

Run each `python3` command in this skill exactly as written, as a Bash call of its own, with no variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a permission prompt in later turns.

## 1. Prepare

Pass the session's scratchpad directory as an absolute path:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/inspection.py prepare <scratchpad>
```

It runs lint's checks and prints `{"run", "units": [{"unit", "prompt", "result"}]}`. On exit 2, report stderr as the cause and stop.

## 2. Judge and check

Read `${CLAUDE_PLUGIN_ROOT}/skills/inspect/judging.md` and follow it. Its check command is:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/inspection.py check <run>
```

## 3. Merge

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/audit.py merge <run>
```

It merges the findings, looks up the open issues of the GitHub repository when there is one, and prints `{"findings", "fileable", "mode", "reason", "target"}`. `findings` is the path of a Markdown file listing the findings that can be filed. On exit 2, report stderr as the cause and stop.

## 4. Group

Read the `findings` file. Put findings that one change fixes together in one group: the same rule, the same file section, or one fix that removes several of them. Keep unrelated findings apart. Write with the Write tool to `<run>/groups.json`:

```json
{"groups": [{"title": "...", "reason": "...", "findings": ["C1-0123abcd", "..."]}]}
```

- `title`: one line of at most 256 characters, the issue's title: what to change.
- `reason`: why these findings are fixed together, in one or two sentences.
- `findings`: the IDs from the file. Every ID goes in exactly one group.

When `fileable` is 0, write `{"groups": []}`. The next step repairs what is wrong in the file and reports each repair; do not write it twice.

## 5. Finish

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/audit.py finish <run>
```

It writes one report with the groups and the issue drafts beside it, and prints inspect's fields (`json`, `markdown`, `counts`, `dropped`, `failed_units`, `changed_files`) plus `repairs`, `mode`, `reason`, `target`, `drafts: [{"md", "payload", "title", "findings", "similar"}]`, `too_long`, `carried` and `unreadable`.

- **Exit 0 or 1**: the report was written; 1 means it shows at least one `error` finding. Go on.
- **Exit 2**: no report was written. Report stderr as the cause and stop. Do not read an older report in its place.

## 6. Summarize and ask once

Read the Markdown report at the `markdown` path. Report, in this order:

1. The counts by severity, and the number of `ablate` candidates.
2. The checks that did not run (`skipped` and `not_available`), each with its reason, so that a check that did not run is never read as "no problems". Name the `failed_units`.
3. Every `error` and `warning` finding: its check, title, location and suggestion.
4. The `ablate` candidates in one line each. They are never filed.
5. `dropped` and `changed_files`, as inspect reports them, and every entry of `repairs`.
6. `carried`: the findings left out because an open issue already holds them, with the issue numbers; `unreadable`: issues whose findings block could not be read, so their findings may be filed again; `too_long`: findings too long for one issue body, which are only in the report.
7. The path of the report, and the stderr line suggesting a `.gitignore` entry when the script printed one.

Then, by `mode`. To show the drafts, read each draft's `md` file and show its whole text as it is, one after another; never shorten or paraphrase it.

- **`github`**: name the target repository and its visibility from `target`; a `public` repository makes every filed issue public. Show the drafts. Under each, list its `similar` issues: open issues holding a finding of the same check on the same files, which may already cover it. Then ask the question below.
- **`files`**: say that the project is not on GitHub (`reason`). Show the drafts, each with its `md` path.
- **`disabled`**: say that nothing can be filed and why (`reason`).

When there are no drafts, say so.

Then, when the report shows at least one defect (a value in `counts` is above 0), ask one question, in every mode:

- `github` with drafts: file all these drafts as issues, fix the findings now with `/harness-keeper:apply`, or do nothing.
- Any other case: fix the findings now with `/harness-keeper:apply`, or do nothing.

Without a defect, ask nothing.

When the user chooses to fix now, file nothing: invoke `/harness-keeper:apply` with the report's `json` path as its argument and follow it completely. It shows its own plan and asks before it edits; this answer does not approve any edit.

## 7. File

Only after the user approves the drafts as shown, file each draft in order, one Bash call each, with the `payload` path as it was printed:

```bash
gh api --hostname github.com repos/<target repo>/issues --method POST --input <payload>
```

Report each issue's `html_url` from the reply. Stop at the first failure: report it, name the drafts not filed, and do not retry. A failed call may still have created the issue, so a retry could file it twice.

Do not edit a draft or a payload. When the user asks for a change (other groups, other titles), rewrite `groups.json` to match and run step 5 again; it writes a new report and new drafts. Then show them again and ask again.

Audit itself fixes nothing in the harness, and proposes no edits beyond each finding's suggestion. Fixing is the user's decision, and `/harness-keeper:apply` does it.
