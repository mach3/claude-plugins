---
name: test-essentials
description: Lightweight single-pass test tuning for a given implementation scope; add a test for every unguarded case of a completion criterion or plan test item, and for other critical behaviors at most one each and five in total; remove task-added tests that cannot fail, duplicate others, or pin implementation details, correct those that miss the case they were meant for, and flag those that guard no intended behavior. Read-only subagents, normally one, analyze by reading; no coverage runs, mutation, disposable copy, or loops. Covers unit and E2E (Playwright etc.) tests. Use when the user asks for a quick or cheap test check, to add only essential tests, or to trim excessive tests for a change; use /flow:test-optimize instead for a thorough, measured audit. Do not use to commit, push, change the code under test, or change or remove pre-existing test cases.
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/scope.py:*)
---

# Test Essentials

Leave the change with the few tests that guard what matters, and without the tests that guard
nothing. Judge by reading, in one pass. What the completion criteria and the plan's test items name is
checked case by case; beyond that, accept missing edge-case coverage as the price of speed.
`/flow:test-optimize` exists for the thorough, measured version.

Run each `python3` script command in this skill exactly as written, as a Bash call of its own, with no
variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a
permission prompt.

## Boundaries

- Edit only test files and test fixtures. Never change the code under test. When a real bug
  in the code under test shows up, report it and go on: the case it breaks still gets its test, left
  failing, with the one exception step 5 names.
- Add tests only from the critical list (step 2), within its caps; required cases have none. Do not
  add tests "while here".
- Delete or rewrite only tests the task added (new test files, or test cases inside task-owned
  `hunks`). Do not read pre-existing tests for pruning, and do not report on them.
- Never commit, stage, push, create or switch branches, or discard existing changes.
- Do not run coverage, mutation, or a disposable copy, and do not repeat any step. Each step runs
  once; the one exception is asking again for lines missing from an analysis reply (step 3).

## 1. Establish the scope

Resolve the inputs. A caller may pass them; otherwise derive them.

- **Base** — the commit before the task. Run
  `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/scope.py`, adding `--base <rev>` when a caller passed a
  base. It prints `base` (`HEAD` on the default branch, otherwise the merge-base with the remote
  default branch), the changed `files` with their changed lines in `hunks`, and `untracked`. When it
  exits non-zero, or its `warnings` list is not empty, ask the user for the base and run it again
  with `--base`.
- **Intent** — the plan and its issue's completion criteria, which stand outside the plan block, or
  the one of them that exists; without either, the request the change answers. Without any, use the
  evident intent of the diff and say so in the report.
- **Target** — the task-owned changed source files from scope.py's `files` and `untracked`, leaving
  out changes the task does not own (paths or hunks a caller excluded, and the user's pre-existing
  changes), the tests the task added or changed, and the existing test files next to the changed
  source (read only to find where a new test belongs and whether a behavior is already guarded).
- **Test command** — the project's unit and E2E commands, from `package.json` scripts and runner
  configs, narrowed to the related files.
- **Comment-replacing tests** (optional, from a caller) — task-added tests that
  `/flow:comment-optimize` wrote to replace a comment stating a behavior. They guard behavior the code already had, which the
  intent rarely names, so flag rule 5 does not apply to them. Removal rules 1–4 still do.

Skip the skill, and say why, when the changes contain neither code a test can exercise nor tests the
task added or changed, or when the project has no command that runs tests.

Write the **behavior list**: the behaviors the intent adds or changes, taken from the intent and
split into lines as **Cases** in step 2 says. Do not widen it from the diff; a branch the diff contains
but the intent does not name is not a behavior here.

## 2. Criteria

**Cases** — how the behavior list is split into lines:

- A completion criterion or a plan test item gets one line per case, marked **required**. Plan test
  items are the items under the plan's Tests and verification (テスト・検証); a step's Check counts only
  when an item points to it. An item that repeats another adds no line, and neither does one that
  only names a command to run. Every other behavior is one line, and so is every behavior of an intent
  that has neither criteria nor test items.
- An item stands for what it points to: "covers the checks listed in steps 1–3" is the list in those
  steps. A term that another part of the intent enumerates takes that enumeration: "refuses an invalid
  file" is one case per kind of invalid file the plan lists.
- The cases are:
  - each one the text enumerates ("of either kind", "with and without", a list of inputs, "each X" when
    the intent lists the X);
  - each output the intent names for the result; with several inputs, each output it names for each one;
  - both sides of a condition on the result. "Exactly when", "only when", "unless", "apart from" and
    "at most N" are examples; so is a plain "when" whose other side gives a different result. With
    several operands, each one failing alone is a case.
- For the side where a condition does not hold, take the nearest input, the one a wrong implementation
  would get wrong: for "names of at most 20 characters are accepted", a name of 21, not an empty one.
- Leave out a case that only a live run or reading can check, such as the text of a skill or a check
  the plan assigns to a live run, and list it apart with the reason. When part of it is the output of
  code a test can run, that part stays.

**Guarded** — a line is guarded only when all three of these can be cited from one test. Otherwise it is
`none`, even when a test touches the behavior or is named after the case. Task-added and pre-existing
tests both count. For a line that is not required, the three only have to cover the behavior's main
result.

1. The test line that supplies the input that sets this case apart.
2. The line that asserts this case's result, on the output the case names, or on the one the user sees
   when the intent names none.
3. The change to the code under test that this test would catch because of this input: the branch that
   handles the input, removed or inverted. Trace the input to that branch; an input dropped earlier
   does not reach it. A change that would fail the test without this input too does not count. When two
   branches each give the result alone, removing both counts. Only when no code handles the case, as
   with a file the change must leave alone, name the wrong action the test would catch instead.

**Critical (may add a test)** — only these:

1. A required case that is `none`.
2. Any other behavior on the behavior list that a caller or user directly observes and that is `none`.
3. For a bug-fix task: one regression test that reproduces the fixed bug, when none exists.
4. A changed branch involving authentication or authorization, payment or billing, data loss or
   corruption, or sending data outside the system, when no test guards it.

Caps: none for rule 1, since the plan already decided to check those cases. For rules 2–4, at most one
new test per behavior, five in total; when more qualify, keep the ones whose failure would cost the
user most and report the rest. Put the cases of one behavior into one test where the file's style
allows it (a table, `subTest`); that counts as one test.

Everything that no critical rule covers is not added; list it in one line each in the report: boundary
values, other error branches, display details, defensive code, and an unguarded part of a behavior that
is not required.

Prefer a unit test. Add an E2E test only when the behavior is a screen flow no unit test can
observe.

**Correct (task-added tests only)**: a test meant for a case that is `none` is the one to correct,
whichever rule below also fits it: it is neither removed nor flagged. With several such tests for one
case, correct one; the rules below apply to the others.

**Remove (task-added tests only)**:

1. Cannot fail: no assertion, asserts a constant, or asserts only on a mock of the unit under test.
2. Duplicate: same input class and same assertions as another test that stays. Tests for different
   cases are not duplicates.
3. Pins implementation: asserts private state or internal call order, so it fails on refactoring
   without any behavior change. Rewrite it to assert observable behavior when it is the only test
   for a critical behavior; otherwise remove it.
4. E2E repeating branch combinations that unit tests already cover; keep one representative case.

**Flag (task-added tests only, report and do not remove)**:

5. Off-list: guards no behavior on the behavior list and no critical rule (1–4). Such a test can be
   correct and able to fail, yet guard something the intent never asked for. The behavior list is
   only as good as the intent, so leave the decision to the user. Comment-replacing tests (step 1)
   are exempt. A test of another part of a listed behavior is not off-list either, and is left as it
   is.

Every finding must cite `file:line`. A finding without it is dropped.

## 3. Analyze (read-only subagents)

Launch one read-only subagent. Give it the base, intent, behavior list, target files, and the
criteria in step 2 verbatim. Tell it which tests the task added and which of them are
comment-replacing tests, and that it must not edit files or
run tests. It returns two tables, facts with `file:line` only:

- **Behavior map** — one row per line of the list, marked required or not: the three citations of
  **Guarded**, or `none` with the citation that is missing and why; for a `none` row, the task-added
  test that was meant for the case, if any; for a guarded row that is not required, the parts of the
  behavior no test guards; and which critical rule (1–4) applies, if any.
- **Task-added tests** — each task-added test → what it asserts, the behavior on the list or
  critical rule it guards (or `none`), and which removal or flag rule (1–5) applies, if any, naming
  the test it duplicates for rule 2.

When the list has more than about 60 lines, split it into as few shares as keep each within that, with
the lines that the same files answer in one share. Launch one subagent per share, in parallel in one
message and in the foreground (`run_in_background: false`); each maps its share. The first also gets
the whole list, only to return the task-added tests table, since duplicates show only across all lines.
When a reply leaves out lines it was given, send those back once; map any still missing yourself.

## 4. Verify and apply

The parent verifies each item before acting: open the cited lines and confirm the claim. Drop items
the code does not support.

A wrong "guarded" leads to no action, so it is checked too. A row without all three citations is
`none`. For every required row called guarded, check the third citation against **Guarded**, opening the
code when the row does not settle it. A row you turn into `none` names the task-added test it cited as
the one meant for the case. Check also that each case left out in step 1 is one no test can run.

- **Correct** — When a `none` row names the task-added test that was meant for the case, fix that
  test's input or assertion instead of adding another. When its present input or assertion guards
  another line, keep it and put the missing one beside it.
- **Add** — For each other critical gap, within the caps, add a test next to the tests
  that already cover the code, following their style and helpers. Adding a row to the table of a
  pre-existing test counts as adding; the rest of that test stays as it is. Assert the observable
  result the behavior names; do not mock the unit under test.
- **Remove** — After the corrections and additions, judge each removal again, and check whether a
  corrected or added test now duplicates a task-added one; the other one is then the one to remove.
  Delete, merge, or rewrite each task-added test these checks confirm. Before deleting a duplicate, confirm the test it duplicates stays, still supplies
  an input of the same class and asserts the same result. Do not touch tests flagged only by rule 5.

## 5. Run and report

Run the related unit tests once, and the related E2E tests when any were added or changed. Before
an E2E run, check whether the dev server port is already in use (`lsof -i :<port>`) and reuse that
server rather than starting another; stop any server you start. If a new or corrected test fails on the real
code, fix the test's input or assertion; if the code is wrong, leave the failing test in
place and report it with the bug. Only when the bug keeps the test from running at all, such as a module
that fails to load, undo what this run added for the case, putting a corrected test back as it was, and
report the case as left without one. Do not start another analysis.

Report:

- base, intent source, and the behavior list;
- tests added, each with the behavior and critical rule it covers;
- tests corrected, each with `file:line` and the case it now covers;
- required cases left without a test, each with its reason: the project's test setup cannot produce the
  input, or a bug in the code keeps any test of the case from running;
- cases left out because only a live run or reading can check them;
- tests removed, merged, or rewritten, each with its removal rule and `file:line`;
- off-list tests (rule 5) for the user to decide, each with `file:line` and what it asserts;
- critical gaps left over the caps or, for a line that is not required, left without a test by a bug as
  above, and non-critical gaps, one line each;
- the test commands run and their results;
- any real bug found in the code under test;
- confirmation that nothing was committed or staged.
