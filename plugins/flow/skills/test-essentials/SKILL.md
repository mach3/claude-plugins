---
name: test-essentials
description: Lightweight single-pass test tuning for a given implementation scope; add tests only for critical behaviors from a closed list (at most one per behavior, five in total) and remove task-added tests that cannot fail, duplicate others, or pin implementation details, and flag task-added tests that guard no intended behavior. One read-only subagent analyzes by reading; no coverage runs, mutation, disposable copy, or loops. Covers unit and E2E (Playwright etc.) tests. Use when the user asks for a quick or cheap test check, to add only essential tests, or to trim excessive tests for a change; use /flow:test-optimize instead for a thorough, measured audit. Do not use to commit, push, change the code under test, or touch pre-existing tests.
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/scope.py:*)
---

# Test Essentials

Leave the change with the few tests that guard what matters, and without the tests that guard
nothing. Judge by reading, in one pass. Accept missing edge-case coverage as the price of speed;
`/flow:test-optimize` exists for the thorough, measured version.

Run each `python3` script command in this skill exactly as written, as a Bash call of its own, with no
variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a
permission prompt.

## Boundaries

- Edit only test files and test fixtures. Never change the code under test. When the analysis
  reveals a real bug in the code under test, stop and report it.
- Add tests only from the critical list (step 2), within its caps. Do not add tests "while here".
- Delete or rewrite only tests the task added (new test files, or test cases inside task-owned
  `hunks`). Do not read pre-existing tests for pruning, and do not report on them.
- Never commit, stage, push, create or switch branches, or discard existing changes.
- Do not run coverage, mutation, or a disposable copy, and do not repeat any step. Each step runs
  once.

## 1. Establish the scope

Resolve the inputs. A caller may pass them; otherwise derive them.

- **Base** — the commit before the task. Run
  `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/scope.py`, adding `--base <rev>` when a caller passed a
  base. It prints `base` (`HEAD` on the default branch, otherwise the merge-base with the remote
  default branch), the changed `files` with their changed lines in `hunks`, and `untracked`. When it
  exits non-zero, or its `warnings` list is not empty, ask the user for the base and run it again
  with `--base`.
- **Intent** — the plan, completion criteria, or request the change answers. Without one, use the
  evident intent of the diff and say so in the report.
- **Target** — the task-owned changed source files from scope.py's `files` and `untracked`, leaving
  out changes the task does not own (paths or hunks a caller excluded, and the user's pre-existing
  changes), the tests the task added or changed, and the existing test files next to the changed
  source (read only to find where a new test belongs and whether a behavior is already guarded).
- **Test command** — the project's unit and E2E commands, from `package.json` scripts and runner
  configs, narrowed to the related files.
- **Comment-replacing tests** (optional, from a caller) — task-added tests that
  `/flow:comment-optimize` wrote to replace a comment stating a behavior. They guard behavior the code already had, which the
  intent rarely names, so rule 5 does not apply to them. Rules 1–4 still do.

Skip the skill, and say why, when the changes contain neither code a test can exercise nor tests the
task added or changed, or when the project has no command that runs tests.

Write the **behavior list**: the behaviors the intent adds or changes, one line each, taken from the
intent. Do not widen it from the diff; a branch the diff contains but the intent does not name is
not a behavior here.

## 2. Criteria

**Critical (may add a test)** — only these:

1. A behavior on the behavior list that names a completion criterion, or that a caller or user
   directly observes, and that no test guards.
2. For a bug-fix task: one regression test that reproduces the fixed bug, when none exists.
3. A changed branch involving authentication or authorization, payment or billing, data loss or
   corruption, or sending data outside the system, when no test guards it.

Caps: at most one new test per behavior, five in total. When more qualify, keep the ones whose
failure would cost the user most and report the rest. Everything else (boundary values, other error
branches, display details, defensive code) is not added; list it in one line each in the report.

Prefer a unit test. Add an E2E test only when the behavior is a screen flow no unit test can
observe.

**Remove (task-added tests only)**:

1. Cannot fail: no assertion, asserts a constant, or asserts only on a mock of the unit under test.
2. Duplicate: same input class and same assertions as another test that stays.
3. Pins implementation: asserts private state or internal call order, so it fails on refactoring
   without any behavior change. Rewrite it to assert observable behavior when it is the only test
   for a critical behavior; otherwise remove it.
4. E2E repeating branch combinations that unit tests already cover; keep one representative case.

**Flag (task-added tests only, report and do not remove)**:

5. Off-list: guards no behavior on the behavior list and no critical rule (1–3). Such a test can be
   correct and able to fail, yet guard something the intent never asked for. The behavior list is
   only as good as the intent, so leave the decision to the user. Comment-replacing tests (step 1)
   are exempt.

Every finding must cite `file:line`. A finding without it is dropped.

## 3. Analyze (one subagent)

Launch one read-only subagent. Give it the base, intent, behavior list, target files, and the
criteria in step 2 verbatim. Tell it which tests the task added and which of them are
comment-replacing tests, and that it must not edit files or
run tests. It returns two tables, facts with `file:line` only:

- **Behavior map** — each behavior on the list → the test(s) that guard it, with the asserted
  result, or `none`; and which critical rule (1–3) applies, if any.
- **Task-added tests** — each task-added test → what it asserts, the behavior on the list or
  critical rule it guards (or `none`), and which removal or flag rule (1–5) applies, if any, naming
  the test it duplicates for rule 2.

## 4. Verify and apply

The parent verifies each item before acting: open the cited lines and confirm the claim. Drop items
the code does not support.

- **Add** — For each critical gap within the caps, add a test next to the tests that already cover
  the code, following their style and helpers. Assert the observable result the behavior names;
  do not mock the unit under test.
- **Remove** — Delete, merge, or rewrite each confirmed task-added test. Before deleting a duplicate,
  confirm the test it duplicates stays and asserts the same result. Do not touch tests flagged
  only by rule 5.

## 5. Run and report

Run the related unit tests once, and the related E2E tests when any were added or changed. Before
an E2E run, check whether the dev server port is already in use (`lsof -i :<port>`) and reuse that
server rather than starting another; stop any server you start. If a new test fails on the real
code, fix the test's input or assertion; if the code is wrong, report it as a bug. Do not start
another analysis.

Report:

- base, intent source, and the behavior list;
- tests added, each with the behavior and critical rule it covers;
- tests removed, merged, or rewritten, each with its removal rule and `file:line`;
- off-list tests (rule 5) for the user to decide, each with `file:line` and what it asserts;
- critical gaps left over the caps, and non-critical gaps, one line each;
- the test commands run and their results;
- any real bug found in the code under test;
- confirmation that nothing was committed or staged.
