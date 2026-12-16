---
name: next
description: Tell where the current work stands in the flow (issue, plan, build, commit, push, pull request) and which /flow command or manual step comes next, read-only. Use when the user says "/flow:next", "what's next", "where am I in the flow" or "which flow skill should I run"; do not use to run the next skill, change files, or judge whether a pull request can be merged.
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/stage.py:*)
---

# Next

Report the stage of the work and the next step, with the reason in one line. This skill only
reads. Running the next skill is the user's choice.

Run each `python3` script command in this skill exactly as written, as a Bash call of its own, with no
variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a
permission prompt.

## Boundaries

- Read-only. Never change a file in the repository, a branch, an issue or a pull request. Write
  only to the session's scratchpad.
- Never run the next skill, and never push, commit or merge.
- Do not judge an open pull request. `/flow:gate` does that.

## 1. Resolve the repository and the issue

Determine the repository and its default branch with a read-only command such as `gh repo view --json nameWithOwner,defaultBranchRef`.
Never guess between plausible repositories. Take an issue number from the arguments when there is
one; otherwise `stage.py` uses the issue the branch is named for (`<type>/<number>-…`).

## 2. Read the stage

Run the script, adding `--issue <number>` when the arguments gave one:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/stage.py --repo <owner/repo> --default-branch <default>
```

When `need` is not empty, fetch every entry in the same turn, each into its own file in the
session's scratchpad:

```bash
curl -sSL --fail-with-body -H "Authorization: Bearer $(gh auth token)" -o <file> "<url>"
```

Then run the script once more with the same arguments plus `<flag> <file>` for each entry. Stop and
report when `curl` or the script fails; the script's message says why (an API error,
`origin/<default>` not fetched, a pull request number given as the issue).

## 3. Report

In the user's language, report:

- the stage;
- the next step: the `command` of a `skill` step as it is, or the `action` of a `manual` step in
  words:
  - `switch_branch` — switch to a branch, or finish the rebase or bisect in progress
  - `push` — push the branch
  - `sync` — fetch, then bring the branch level with its origin copy
  - `check_remote` — origin could not be reached; show `facts.error`
  - `fix_issue_markers` — the issue's implementation-plan markers are broken; fix them by hand
  - `done` — the pull request is merged; nothing is left in the flow
- the reason in one line, from the stage and `facts`.

Add these where they apply:

- `no_issue` with `facts.branch_number` set: if the branch is for that issue, run
  `/flow:next <number>`.
- `uncommitted`: untracked files count as changes too. `/flow:build` already ran `/flow:polish`;
  for work done by hand, run `/flow:polish` before committing.
- `pr_open`: `/flow:gate` judges the pull request and names the next step for each must and want
  item; the user merges once it says READY, or once every want item of a FIX FIRST is handled
  (running `/flow:gate` again after a push or a body edit).
