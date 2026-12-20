---
name: commit
description: Commit the working tree's changes, split by concern. Reads staged, unstaged and untracked changes, groups them into self-contained commits (or one commit when they share a single concern), presents the plan with a Conventional Commits message for each, and after approval stages and commits each group in order. Adds a ticket, version or date prefix and an issue number such as (#42) taken from the branch name. Use when the user says "/flow:commit", "commit this", "split this into commits" or "commit at the right granularity". Arguments are hints for the messages or grouping. Other skills that have already staged exactly what to commit and had the message approved call it with `--pre-approved <message>`.
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/branch_ids.py:*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/branch_sync.py:*) Bash(python3 ${CLAUDE_SKILL_DIR}/scripts/check_files.py:*)
---

# Commit

Turn the working tree into commits. This skill decides what goes into each commit, writes the messages and runs `git commit`. Nothing is staged or committed until the user approves the plan.

Run each `python3` script command in this skill exactly as written, as a Bash call of its own, with no
variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a
permission prompt.

## Modes

Arguments: `$ARGUMENTS` (blank when the skill was invoked without any).

- **Starts with `--pre-approved`**: the rest is a message the caller already had approved, and the index already holds exactly what to commit. Skip the plan and go to [Commit the index](#commit-the-index). This entry point is for other skills, which stage their own files and get the message approved as part of their own plan. Do not offer it to the user.
- **Anything else**: treat the arguments as hints (a message to build on, or how to group) and follow [Plan and commit](#plan-and-commit). With no arguments, plan from the diff alone.

## Staging boundary

The user's own setup may forbid the agent from running `git add`. Invoking this skill in plan mode counts as permission for the staging below, and for nothing more:

- `git add <files>` with the files of one approved group, named one by one. Never `git add -A`, `git add .`, a directory, or `git add -p`
- `git reset` (unstage only, never `--hard`) only when the user picks option 2 in step 2

In `--pre-approved` mode, never stage or unstage anything. Commit the index as the caller left it.

## Plan and commit

### 1. Read the changes

```bash
git status
git diff
git diff --staged
```

Read untracked files listed by `git status` when their names do not say enough. If nothing changed, say so and stop.

On a branch other than the default branch, check that `/flow:polish` has covered the code changes. Take the default branch from `gh repo view --json defaultBranchRef`; when that fails, as without a GitHub remote, from the `default_branch` that `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/branch_sync.py` prints, and when it is null or the script fails, ask. Code `/flow:polish` has not covered is code changed after the last `/flow:polish` run in this conversation finished, on its own or inside `/flow:build` or `/flow:revise`, or changed by hand. A `/flow:build` or `/flow:revise` that stopped before its polish leaves its code uncovered. When the conversation cannot tell, as in a new session, ask. Documentation-only changes do not count. When some code is not covered, name those files, suggest `/flow:polish`, and stop. Continue only when the user says to commit anyway.

### 2. Keep what the user staged

If the index already holds changes, the user may have staged them on purpose. Do not unstage them silently. Ask which of these to do:

1. **Commit the staged changes as the first group as they are**, and split the rest. Check first that the staged set is self-contained by the rules in step 3. If something it needs is unstaged (a module it imports, its test, the lockfile for a manifest change), suggest adding it, or suggest option 2
2. **Unstage everything** with `git reset` and split all changes from scratch
3. **Stop**

Skip this step when nothing is staged.

### 3. Group by concern

Group every changed file by concern:

- **Type**: feat, fix, docs, refactor, test, chore and style changes go in separate commits
- **Area**: changes of the same type to independent features, modules or directories go in separate commits
- **Self-contained**: each commit must leave the repository working (builds and references resolve). Keep these together:
  - an implementation and its tests
  - a new module and the code that imports it
  - a dependency manifest (package.json and the like) and its lockfile
  - both halves of a rename or move
- **Noise**: formatting-only changes and typo fixes unrelated to the main change go in their own commit

Split by whole files only, never by hunk. When one file mixes unrelated changes, put it in the group of its main concern and say so in the plan.

Order the commits by dependency (foundation before its users), otherwise by importance.

### 4. One commit or several

If you chose option 1 in step 2, there are at least two commits already: go to step 5.

When every change belongs to one concern, there is nothing to split. Say so in one line, then go to step 5 with a plan of one row. The approval of that row covers staging every changed file.

### 5. Present the plan and get approval

Build each row's message with [Write the message](#write-the-message), then show the plan:

```
| # | type | files | message |
|---|------|-------|---------|
| 1 | feat | src/auth/login.ts, src/auth/login.test.ts | feat: add login (#42) |
| 2 | docs | README.md | docs: describe how to log in (#42) |
```

- After the table, give the reason for the grouping in one or two sentences: why these are apart, why those are together
- Note any file that mixes concerns and could not be split
- Warn about every file the [safety check](#safety-check) flags, and ask whether to leave it out
- When the user regroups or edits a message, update the plan and show it again

Do not stage or commit anything before approval. Approving the plan approves every message in it as written.

### 6. Stage and commit each group

For each group, in the approved order, one Bash call at a time. Never run `git add` and `git commit`
in parallel or in one command: when the `git add` is refused or fails, the commit would still run on
whatever the index holds.

1. `git add -- <the group's files>`, naming each file. Write a name that contains `*`, `?`, `[` or `\`, or starts with `:`, as `":(literal)<file>"`, so it is not read as a pattern. For the group kept from step 2 option 1, add only the files the plan added to it: the files the user staged are committed as they staged them, and re-adding them would stage the hunks they left out
2. [Commit the index](#commit-the-index) with the approved message
3. Confirm the commit succeeded before moving to the next group

If a commit fails, or the user rejects a message, stop. Do not stage the remaining groups. Report which groups were committed and which changes are left.

### 7. Report

Show the result with `git log --oneline -<N>`, and list any changes left in the working tree (files left out on purpose, and so on).

## Write the message

### Identifiers from the branch name

Run the script once per invocation and use its output as is. Do not read the branch name yourself.

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/branch_ids.py
```

It prints JSON:

```json
{"branch": "fix/42-login-redirect", "prefix": null, "prefix_kind": null, "confirm_prefix": false, "issue": 42}
```

- **`prefix`** goes before the message. It is a ticket number (`feature/PROJ-123-add-login` → `PROJ-123`), or failing that a version (`release/v2.1.0` → `v2.1.0`), or failing that a date (`deploy/20260319-fix` → `20260319`)
- **`confirm_prefix`** is true when the prefix may not be meant as one: a version, a date, or a ticket whose key (`PROJ` in `PROJ-123`) the repository's recent commit messages do not start with, such as `UTF-8` in `fix/UTF-8-decoding`. Ask whether to use it, as part of the plan in plan mode. Otherwise use it without asking
- **`issue`** is appended as ` (#42)` without asking. The script already leaves out digits that belong to a ticket, a version or a date

### Message

- One line in Conventional Commits form: `<type>: <subject>`. Types: `feat`, `fix`, `docs`, `style`, `refactor`, `test`, `chore`, `perf`, `build`, `ci`, `revert`. When the project's CLAUDE.md sets other rules, follow them
- Write the subject in the language of the repository's recent commits (`git log --format=%s -10`)
- When the user gave a message as a hint, build on it and reshape it into this form: `fix login bug` → `fix: fix login bug`
- Put the prefix first and the issue number last: `PROJ-123 feat: add user authentication (#42)`

## Commit the index

### Safety check

The script flags files that probably should not be committed:

```bash
# plan mode: the files of the plan, as they are in the working tree
python3 ${CLAUDE_SKILL_DIR}/scripts/check_files.py <file>...
# --pre-approved mode: everything staged
python3 ${CLAUDE_SKILL_DIR}/scripts/check_files.py --staged
```

It prints `{"checked": N, "findings": [...]}`. Each finding names the `file`, a `category` (`secret`, `build`, `os-editor`, `binary` or `log-db`) and a `reason`; secrets found in the added lines also carry the masked `match`.

Findings are candidates. List them and ask whether to leave each file out, even in `--pre-approved` mode. Do not drop a file on your own, and do not wave a finding away without saying why.

In plan mode, run the check on the files of the plan in step 5, so the warnings come with the plan. For the group kept from step 2 option 1, check what will be committed: `check_files.py --staged <its files>`. When a group later gains a file that was not in the plan, check that file before committing.

### In `--pre-approved` mode

If nothing is staged, say so and stop. Otherwise read `git diff --staged` and check that the message fits it. Add the issue number from the branch name, and the prefix when `confirm_prefix` is false, without asking; leave out either one when the message already has it. When `confirm_prefix` is true, ask whether to add the prefix. If the message needs any other change (it plainly does not match the diff, for example), ask the user instead of changing it.

### Commit

```bash
git commit -m "<approved message>"
```

- Add no Co-Authored-By trailer or other metadata

## Never

- Use `git add -A`, `git add .`, a directory, or `git add -p`
- Stage or commit before the plan is approved
- Unstage what the user staged without asking
- Push. Pushing is up to the user
