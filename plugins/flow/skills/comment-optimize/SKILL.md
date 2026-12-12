---
name: comment-optimize
description: Optimize code comments in a given scope; delete comments that carry nothing the code does not already say, fix or delete comments the code contradicts, move claims about behavior into tests that assert them, move what naming, types, or assertions can express into the code, and keep only a closed list (exported API docs, specific reasons, warnings with consequences, tracked TODOs), deleting everything else. Default scope is the task-owned diff; paths or globs given as arguments widen it to whole files. Edits comments, tests, and behavior-preserving local refactors only, proposes function extractions without applying them, then reports the uncommitted result; `--dry-run` reports every planned change without editing anything. Use when the user says "/flow:comment-optimize", "clean up the comments", "remove unnecessary comments", "replace comments with tests" or "optimize the comments"; do not use to write new documentation, change behavior, commit, or push.
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/scope.py:*) Bash(python3 ${CLAUDE_SKILL_DIR}/scripts/snapshot.py:*)
---

# Comment Optimize

A comment earns its place only when it says something the code, the tests, and the types cannot.
Agents write far more comments than that, so this skill keeps a closed list of comment kinds and
removes the rest: a claim that should be executable becomes a test or code, and everything else is
deleted.

Run each `python3` script command in this skill exactly as written, as a Bash call of its own, with no
variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a
permission prompt.

## Boundaries

- Never change behavior. Code edits are limited to renaming locals and private members, extracting
  a well-named variable or constant, adding a type, or adding an assertion that only restates an
  invariant the code already relies on. Do not rename exported symbols.
- Never extract a function. Where to cut and what to name it is a design decision; propose it in the
  report and leave the code and the comment as they are.
- With `--dry-run`, edit nothing at all: no comments, code, or tests. Classify, verify, and report
  what would change.
- Edit test files only to add tests that replace a comment. Do not rewrite or delete existing tests.
- Never commit, stage, push, or switch branches.
- Project rules win over this skill. If `CLAUDE.md`, a lint rule, or the surrounding code requires a
  comment form (JSDoc on every export, license headers, `// SAFETY:` blocks), keep it. When a
  written rule and the existing code disagree, follow the code and list the disagreement in the
  report.
- Launch subagents and long-running commands in the foreground (`run_in_background: false`);
  launch parallel subagents as several Agent calls in one message. A background task's completion
  notification starts a new turn, the `allowed-tools` permission for this skill's scripts does not
  carry into it, and every later script call asks for approval.

## 1. Establish the scope

- **No argument** — comments added or changed in the task-owned diff. Run
  `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/scope.py` (with `--base <rev>` when a caller passed a base).
  It prints the `base` (`HEAD` on the default branch, otherwise the merge-base with the remote
  default branch), the changed `files` with their changed lines in `hunks`, and `untracked`. The
  lines in scope are the `hunks` lines and every line of an `untracked` file. When it exits non-zero,
  or its `warnings` list is not empty, ask the user for the base and run it again with `--base`.
  Leave out changes the task does not own, such as the user's pre-existing changes. Untouched
  comments in the same file are out of scope.
- **Paths or globs** — every comment in those files.
- **`--dry-run`** — combinable with either scope. Run steps 1–5 without applying anything, skip
  steps 6 and 7, and report.
- **From a calling skill** — a calling skill may pass the base and the excluded
  changes (paths or hunks the task does not own, such as the user's pre-existing changes). Use the
  base as given (`--base`) instead of deriving it, and treat comments inside excluded changes as out of scope:
  do not classify, edit, or report them.
- Find the project's test command and the test files that sit next to the target source. If the
  project has no test runner, the "test" outcome below is unavailable: such comments stay and are
  listed in the report.

If the scope contains no comment lines (for diff scope: no added or changed line in the task-owned
diff is, or is inside, a comment), stop here and report "no comments in scope". Do not launch the
subagent or run the linter.

### Snapshot (skip with `--dry-run`)

The working tree may already hold the user's uncommitted or untracked changes, so `git diff` cannot
show what this skill changed. Keep a snapshot and write this skill's own changes to a patch.

- Run `python3 ${CLAUDE_SKILL_DIR}/scripts/snapshot.py init` once. It prints the `snapshot`
  directory and the `root` (the git top level, or the current directory outside git).
- Before the first edit to any file in steps 2–7 (source, test, or fixture; lint autofix included),
  run `python3 ${CLAUDE_SKILL_DIR}/scripts/snapshot.py save <snapshot> <file>...` with absolute
  paths or paths relative to the root. A file you are about to create is saved the same way. Saving
  a file again does nothing, so save whenever unsure; a lint autofix may touch several files, so
  save every file in the linter's scope before running it.
- After step 7, run `python3 ${CLAUDE_SKILL_DIR}/scripts/snapshot.py patch <snapshot>`. It writes
  `changes.patch` with one block per changed file and prints the `patch` path, the `reverse` command,
  which also removes created files, and the `created` files.

## 2. Hand the mechanical categories to the linter

Some categories are decided by form alone. A lint rule decides them the same way every run, and CI
keeps them from coming back, so do not spend judgment on them when a rule covers them.

| Category | Rules that cover it (examples) |
|---|---|
| Unused disable directive | ESLint `linterOptions.reportUnusedDisableDirectives` / `--report-unused-disable-directives`; Ruff `RUF100` |
| Unused `@ts-expect-error`, `@ts-ignore` | TypeScript itself (unused `@ts-expect-error` is an error); `@typescript-eslint/ban-ts-comment` |
| Commented-out code | `etc/no-commented-out-code`; SonarQube S125; Ruff `ERA001` |
| TODO / FIXME without an issue link | `unicorn/expiring-todo-comments`; Ruff `TD003` |
| Doc comment that only restates the name | `jsdoc/informative-docs` |

For each category, check the project's lint and type-checker config (the effective config, not only
the root file) and record whether a rule covering it is enabled.

- **Covered** — run that linter or type checker on the scope. Apply its findings in scope: delete
  the flagged comment, or use the tool's autofix when it has one (with `--dry-run`, run the tool
  without autofix and only record its findings). Exclude the category from step 3.
- **Not covered** — judge the category by reading in step 3 as usual, and add a recommended rule
  for it to the report. Do not edit the lint config; adding a rule changes the whole project and is
  the user's decision.

A rule name in the table is a starting point, not proof: confirm the plugin is installed and the
rule exists in the installed version before counting it as covered or recommending it. A rule counts
as covering a category only when it flags exactly that category; a rule that flags every TODO would
delete tracked ones too, so it does not cover "TODO without an issue link".

## 3. Criteria

Deletion is the default. A comment stays only when it is on the keep list below; the burden of
proof is on keeping. Each comment in scope gets exactly one outcome. Check them in this order; the
first that fits wins. Skip any category step 2 marked as covered.

**Obviousness test.** Ask: if this comment were deleted, would a reader fluent in the language and
familiar with this codebase lose any information? Judge against the names, types, and code the
comment sits next to, at any size (a line, a block, a function header). If nothing would be lost,
the comment is obvious. For a doc comment on an exported symbol, judge against the signature only
(name, parameter names, types), not the body: its reader sees it on hover without opening the
implementation, so what the body makes obvious may still be missing from the signature.

1. **Keep — tool directive.** `eslint-disable`, `@ts-expect-error`, `# type: ignore`, `noqa`,
   pragmas, build tags, license headers, doc comments consumed by a generator the project actually
   runs. Do not touch, except to delete a directive that suppresses nothing (verify by removing it
   and running the linter or type checker).
2. **Fix or delete — wrong.** The comment contradicts the code (stale parameter names, behavior that
   changed, a TODO already done). Fix it when the corrected comment qualifies for the keep list;
   otherwise delete it. If you cannot tell whether the comment or the code is wrong, keep both and
   report it as a possible bug.
3. **Keep — on the keep list.** Only these, and only the part that qualifies:
   - **K1 Exported API doc** — a doc comment on an exported symbol that tells a signature-only reader
     something the signature does not (it fails the obviousness test against the signature). Within
     it, drop tags that repeat the type annotation (`@param {string} id` → `@param id`, and drop the
     tag entirely when no description remains) and sentences that only restate the name.
   - **K2 Specific why** — names at least one of: a concrete constraint (an external API's behavior,
     a measured performance limit, a security requirement, a platform or library bug), a link to an
     issue, document, or incident, or an alternative that was tried or rejected and why. A
     justification that names none of these does not qualify: `// for readability`,
     `// for performance`, `// to be safe`, `// best practice`. Compress to at most two lines.
   - **K3 Warning with a reason** — warns against a plausible edit and says what breaks if it is
     made. A warning without the consequence (`// do not change this`) does not qualify.
   - **K4 Tracked TODO** — a TODO or FIXME that carries an issue link or ticket id.
   When the same keep-list comment is repeated at several sites, keep the one at the definition and
   delete the copies.
4. **Test — a claim about behavior.** The comment states what the code does for some input:
   examples (`// parse("1h") => 3600`), edge cases (`// returns [] when the list is empty`),
   invariants (`// result is always sorted`), ordering or call contracts (`// must be called after
   init()`). Write a test that asserts the claim, then delete the comment. Details in step 6.
5. **Code — expressible by naming, types, or assertions.** Only for a comment that passes the
   obviousness test, that is, one carrying information the code lacks; an obvious comment is
   deleted (outcome 6), not turned into a refactor.
   - explains what a magic value means → named constant;
   - explains what a block does → propose extracting a function named after the comment; do not
     apply it, and keep the comment;
   - explains a variable's unit or meaning → rename (`timeout` → `timeoutMs`);
   - states a type or nullability → type annotation;
   - states a precondition the code already depends on → assertion or type guard, only when the
     project already uses that style.
   Apply the other changes and delete the comment.
6. **Delete — everything else.** Name the reason in the report with one of these labels; a comment
   that fits none of them is still deleted, labeled "not on the keep list".
   - *obvious* — fails the obviousness test: restates the code (`// increment i`), summarizes a block
     or function its names already describe (`// fetch the users` above
     `const users = await fetchUsers()`), restates a field or property name (`/** user id */ userId`),
     or explains a language feature or standard library call (`// map over the array`);
   - *internal doc* — a doc comment on a non-exported symbol that is not K2 or K3;
   - *commented-out code*;
   - *history* — authorship or change history (`// changed by X`, `// added for #123`,
     `// fixed bug`), which belongs in git;
   - *narration* — the editing process (`// Updated to use the new API`, `// Now handles null`);
   - *plan steps* — the implementation plan's sequence left in code (`// Step 1: validate input`);
   - *conversation* — references to the request, task, or plan that mean nothing once it ends
     (`// as requested`, `// for the new feature`, `// per the plan`);
   - *boilerplate* — stock phrases before a construct (`// handle error` above `catch`,
     `// safely access` above `?.`, `// cleanup` above a `finally`);
   - *test scaffolding* — `// Arrange` / `// Act` / `// Assert`, or a comment repeating the test
     name;
   - *hedging* — `// should work`, `// just in case`, `// probably unnecessary`. When the uncertainty
     looks real, also report it as a possible bug or test gap;
   - *vague why* — a justification that fails K2;
   - *bare warning* — a warning that fails K3;
   - *untracked TODO* — a TODO or FIXME that fails K4. Quote its full text in the report so the user
     can file an issue for it;
   - *banner* — section banners and closing-brace labels.

When a comment mixes outcomes (a "why" plus a restatement), keep the qualifying part and drop the
rest.

## 4. Classify (read-only subagent)

Hand classification to a subagent with a fresh context. Comments in scope are often ones this
session wrote; judging them in the context that wrote them biases toward keeping them, while a
reader without that context can ask the obviousness test plainly.

Give the subagent only: the target files and, for diff scope, the line ranges in scope; the
categories step 2 marked as covered (to skip); the test command and test file locations; and the
whole of step 3 verbatim. Do not pass the conversation, the task's intent, or your own opinion of
any comment. Tell it not to edit files or run commands that change anything.

When the scope spans many files, split it by directory into a few subagents launched in parallel,
each with the same brief.

The subagent returns one row per comment, facts only:

- `file:line` and the comment text;
- outcome (1–6), and for outcome 3 the keep-list item (K1–K4), for outcome 6 the reason label;
- evidence: for delete, the reason label and, for *obvious*, the code, name, or signature that
  already says it; for wrong, the line it
  contradicts; for test, the claim, the unit to call, and any existing test that already asserts it;
  for code, the proposed change; for K1, what the signature does not say; for K2, the named
  constraint, link, or rejected alternative; for K3, the consequence it names; for K4, the issue.

A row without `file:line` or evidence is dropped.

## 5. Verify and apply

Open the cited lines for every row except tool directives and confirm the evidence yourself before
acting. The subagent may misread; a claim is accepted only when the code supports it. Drop rows the
code does not support, and treat a dropped delete as "keep". For a K2 or K3 row, confirm the comment
itself names the constraint, link, alternative, or consequence the row cites; when it does not, the
comment is a *vague why* or *bare warning* and is deleted.

Then apply outcomes 2, 3 (trimming to the qualifying part), 5, and 6 as step 3 describes (function
extractions stay proposals), and carry outcome 4 rows to step 6. With `--dry-run`, apply nothing and go to step 8.

## 6. Convert behavior claims into tests

- Put the test next to the existing tests for that unit, in their style and with their helpers.
  Assert the observable result the comment states; do not mock the unit under test.
- One test per claim. If an existing test already asserts the same result, add nothing; cite that
  test and delete the comment.
- Run the new test.
  - **Passes** — delete the comment.
  - **Fails** — the comment and the code disagree. Do not delete the comment and do not change the
    code. Remove the failing test and report it as a possible bug with `file:line`, the claim, and
    the actual result.
- A claim that only an E2E test could check, or that needs setup out of proportion to its value
  (external services, timing), stays as a comment. List it in the report.

## 7. Run checks

Run the project's type checker, linter, and the tests related to every file touched. Any failure
caused by a "code" refactor (step 3, outcome 5) means the refactor changed something: revert that
refactor, restore the comment, and report it.

## 8. Report

- the absolute path of `changes.patch` and the command that reverses it, at the top, with the
  files the run created (not with `--dry-run`). Note that the snapshot directory is temporary and
  may be cleared on reboot;
- scope (base or paths) and the number of comments examined;
- for each mechanical category: covered by which rule, or not covered with the recommended rule
  (plugin name and config line);
- deleted comments, grouped by reason label, with `file:line` (one line each; collapse large groups
  of the same label into a count plus examples). Quote deleted untracked TODOs in full;
- comments fixed, with old and new wording;
- comments replaced by tests, each with the test name and `file:line`. A calling skill passes this
  list on to later steps (for example `/flow:test-essentials`) as tests that replace a comment;
- comments replaced by code, each with the refactor applied;
- proposed function extractions, each with `file:line` range, the suggested name, and the comment
  it would replace;
- with `--dry-run`: say so at the top, word every item above as planned rather than done, and list
  the tests that would be written (the claim, the unit, the test file);
- comments kept, counted by keep-list item, with `file:line` for each K2 and K3 so the user can
  check the reason is real;
- claims that could not become tests, and possible bugs found (comment vs. code disagreements);
- conflicts between written project rules and the existing code;
- commands run and their results;
- confirmation that nothing was committed or staged.
