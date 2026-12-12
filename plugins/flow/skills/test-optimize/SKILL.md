---
name: test-optimize
description: Optimize the tests for a given implementation scope in two fixed-order loops; first close test gaps found by coverage and manual mutation, then remove or flag tests that check nothing or duplicate others. A mode argument (`gap`, `prune`, or both by default) runs only one loop. Subagents detect, findings are triaged against fixed priority criteria, and each loop repeats until no P1/P2 finding remains or five rounds pass. Covers unit and E2E (Playwright etc.) tests. Use when the user asks to optimize, strengthen, audit, or prune tests, to check whether tests for a change are sufficient, or to find redundant or meaningless tests; do not use to commit, push, change the code under test, or set up mutation-testing tools.
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/scope.py:*) Bash(python3 ${CLAUDE_SKILL_DIR}/scripts/copy_tree.py:*) Bash(python3 ${CLAUDE_SKILL_DIR}/scripts/ledger.py:*)
---

# Test Optimize

Make the tests for a scope detect what the change does, and drop the tests that detect nothing.
Two axes run in a fixed order, each as its own loop:

1. **Gap loop** — find behavior that can break without any test failing, and add or strengthen tests.
2. **Prune loop** — find tests that cannot fail or only repeat other tests, and remove or flag them.

The order is fixed so the prune loop never sees tests before the gap loop has settled. The prune
loop can still reopen a gap, so it re-checks the gap loop's mutations after every removal (step 4).

Mutation-testing tools (mutator, StrykerJS) are not used. Mutations are made by hand by a subagent.

Run each `python3` script command in this skill exactly as written, as a Bash call of its own, with no
variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a
permission prompt.

## Modes

The first argument selects which loops run. Without one, run both.

| Mode | Runs | Use when |
|---|---|---|
| (none) / `all` | gap loop, then prune loop | the user wants the tests optimized as a whole |
| `gap` | gap loop only | the user asks only whether tests are sufficient, or to strengthen them |
| `prune` | one mutation pass (step 4), then prune loop | the user asks only to find redundant or meaningless tests |

Infer the mode from the request when no argument is given and the request names only one side
("add the missing tests" → `gap`, "remove the unnecessary tests" → `prune`). Otherwise run both. State the
mode in the report.

## Boundaries

- Edit only test files and test fixtures. Never change the code under test to make a test pass or a
  mutant die. When a finding reveals a real bug in the code under test, stop and report it.
- Never commit, stage, push, create or switch branches, or discard existing changes.
- Subagents never edit the user's working tree. Mutations, coverage runs, and anything that writes
  reports happen only in the disposable copy (step 1). Only the parent edits the working tree.
- Delete or rewrite only tests that the task added (new test files, or test cases inside task-owned
  hunks). Findings on pre-existing tests are reported as candidates and left untouched.
- Launch subagents and long-running commands in the foreground (`run_in_background: false`);
  launch parallel subagents as several Agent calls in one message. A background task's completion
  notification starts a new turn, the `allowed-tools` permission for this skill's scripts does not
  carry into it, and every later script call asks for approval.

## 1. Establish the scope and the copy

Resolve the inputs. A caller may pass them; otherwise derive them.

- **Base** — the commit before the task. Run
  `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/scope.py`, adding `--base <rev>` when a caller passed a
  base. It prints `base` (`HEAD` on the default branch, otherwise the merge-base with the remote
  default branch), the changed `files` with their changed lines in `hunks`, and `untracked`. When it
  exits non-zero, or its `warnings` list is not empty, ask the user for the base and run it again
  with `--base`.
- **Intent** — the plan or request the change answers. Without one, use the evident intent of the
  diff and say so in the report.
- **Target** — the changed source files from scope.py's `files` and `untracked`, and the tests that
  exercise them (unit and E2E). Exclude changes the task does not own (paths or hunks a caller
  excluded, and the user's pre-existing changes).
- **Commands** — the project's unit test command, E2E command, and coverage command, read from
  `package.json` scripts and runner configs. Use the coverage feature of the runner the project
  already uses (`vitest --coverage`, `jest --coverage`, Playwright/V8 coverage, etc.). When none is
  configured, coverage is judged by reading, and the report says so. Do not install tools.

Create the disposable copy in a new run directory:

1. Run `python3 ${CLAUDE_SKILL_DIR}/scripts/copy_tree.py create <working tree root> <parent>`, where
   `<parent>` is the session scratchpad when the system prompt names one, and `${TMPDIR:-/tmp}`
   otherwise. It copies the working tree without `.git` and `node_modules` (git-ignored files such
   as `.env.test` are kept) into a new run directory, and prints the `copy`, `ledger` and `matrix`
   paths used below. Every run gets its own directory; never reuse one from an earlier run.
2. Install dependencies there with the lockfile (`pnpm install --frozen-lockfile`, `npm ci`, or
   `yarn install --immutable`). Do not symlink `node_modules`: build caches inside it would be shared
   with the user's running tools.
3. Run the unit and E2E commands in the copy once. If they fail without any mutation, stop: there is
   no baseline to compare against.

E2E guard: before every E2E run in the copy, check whether the URL or port of the Playwright
`webServer` (or equivalent) is already in use (`lsof -i :<port>`). If it is, a
`reuseExistingServer` setting would run the tests against the user's unmutated server and every
mutation would look undetected. Run E2E on a free port via the project's env or config override if
one exists; otherwise skip E2E mutation and report why. Stop every server you start.

Keep a **mutation ledger** at the `ledger` path. Only the parent writes it, and only through
`python3 ${CLAUDE_SKILL_DIR}/scripts/ledger.py record <ledger> <rows.json>`, where `<rows.json>` is
a JSON array the parent writes with its file-writing tool (not with `echo`: mutations contain quotes
and backticks). One row per mutation per round:

- `id` — `M1`, `M2`, … numbered by the parent in the order it records them;
- for a new id: `file_line`, `original`, `replacement`, `behavior` (what it breaks), and `command`
  (the test command run);
- every round: `round`, `ran` (every test that ran), `failures` (every failing test, each with its
  failure line, as `{"test", "line"}`), and `exit_code`.

Test ids are `<test file path relative to the root>::<full test name>`, the same in every round.
Record every failing test, not only the first one; the kill matrix (step 4) depends on it. The
script derives each round's result: killed when a test failed, survived when the command exited 0
and a test ran, and error otherwise (for example a mutation that breaks loading the file). Error
mutations stay out of the matrix; look at them in triage. Pass the ledger to subagents by path.

After the parent edits tests, run
`python3 ${CLAUDE_SKILL_DIR}/scripts/copy_tree.py sync <working tree root> <copy> <changed test files>`;
it also deletes from the copy a test file the parent deleted.

## 2. Triage criteria

Every finding gets exactly one priority by these criteria. Do not reinterpret them per round.

**Gap loop**

- **P1** — A behavior the intent changes or adds can break without any test failing: a surviving
  mutation on that behavior, or changed lines that carry it and no test executes. Also a test for
  the target that never runs (skipped, `todo`, not collected by the runner).
- **P2** — A test executes the changed code but its assertions do not check the changed result (for
  example `toBeVisible()` where the changed text is never asserted), or an error/edge branch in
  the changed code is neither executed nor asserted.
- **P3** — Everything else: surviving mutations that no input can observe (equivalent), defensive
  code, naming or style of tests, gaps outside the intent.

**Prune loop**

- **P1** — A test that cannot fail: no assertion, asserts only on a mock of the unit under test,
  asserts a constant, or is a skipped/`todo` test the task added.
- **P2** — A test whose checks are fully covered by another test (same input class, same
  assertions), an E2E that repeats branch combinations already covered by unit tests beyond one
  representative case, or a test that pins implementation details (private state, internal call
  order) so it fails on refactoring without any behavior change.
- **P3** — Everything else: minor overlap, style, test organization.

Findings must cite evidence: `file:line`, the command and its output line, or the ledger id. A
finding without evidence is dropped, not downgraded.

## 3. Gap loop (at most 5 rounds)

Skip this step in `prune` mode.

Each round:

1. **Detect** — Launch two subagents in parallel. Give each the base, intent, target, commands, copy
   path, the ledger, and the findings already resolved, and tell them to return facts only, not
   priorities. Launch both in every round, including round 2 and later, even when coverage is
   judged by reading and nothing in the source changed: agent judgment varies between runs, and
   detecting again is what the loop is for.
   - *Coverage detector* — in the copy, run the coverage command for the target (or read the
     tests when no coverage is configured) and list changed lines and branches no test executes,
     plus tests in the target that do not run.
   - *Mutation runner* — in the copy, choose mutations from the diff that break behaviors named in
     the intent (invert a condition, change a boundary, drop a call, return a different value).
     Prefer behaviors not yet in the ledger, and re-run survivors from earlier rounds. Use at most
     3 mutations per changed function. Round 1 makes at most 10 mutations; later rounds re-run the
     earlier survivors plus at most 5 new mutations. Apply one at a time and restore the file before
     the next one. For each mutation, run the related unit tests first; run the related E2E tests
     only when no unit test failed, because each E2E run restarts the dev server. Run without
     bail/fail-fast options so every related test runs, and use a machine-readable reporter (for
     example `--reporter=json`) to list each test's result. Record which tests ran, the exit code,
     and every failing test with its failure line. Verify the copy is restored (`diff` against the
     working tree) before returning. Return a ledger row per mutation, in the fields above, in the
     reply; do not write the ledger.

     When the mutation runner returns, the parent runs
     `python3 ${CLAUDE_SKILL_DIR}/scripts/copy_tree.py verify <working tree root> <copy>` before
     recording anything. It fails when a file is missing from the copy or differs from the working
     tree; `extra` lists files only in the copy and changed ignored files (coverage and test output,
     caches), which do not fail it but may include a mutation leftover such as `foo.js-e`. When it
     passes, record the rows. When it fails, drop the rows, run `copy_tree.py sync` with no paths to
     copy the whole tree again, and launch the mutation runner once more. If `verify` fails again,
     stop and report.
2. **Triage** — Assign priorities with the criteria in step 2. The parent triages, or a separate
   subagent that did not detect; detectors never rate their own findings. Before accepting a P1 or
   P2, check its evidence yourself: re-run at least one surviving mutation in the copy, and open the
   cited lines.
3. **Stop check** — If no P1 or P2 remains, end the loop. If this was round 5, end the loop and
   carry the remaining P1/P2 to the report.
4. **Fix** — For each P1/P2, add or strengthen a test in the working tree:
   - Put it next to the tests that already cover the code, following their style and helpers.
   - Assert behavior a caller or user can observe; do not assert on private state or mock the unit
     under test.
   - Run it in the working tree; it must pass on the real code.
   - Sync it to the copy and re-run the mutation it targets; it must now fail there. If it does not,
     the test does not separate the two versions: fix the input or assertion, not the count.

## 4. Prune loop (at most 5 rounds)

Skip this step in `gap` mode.

In `prune` mode the ledger starts empty, so first run one **mutation pass**: launch the mutation
runner from step 3 once, with round 1's limits, and record its rows in the ledger. Do not launch
the coverage detector and do not fix surviving mutations. Report survivors under "gaps seen, not
addressed" without priorities, so the user can run `gap` mode for them.

Before round 1, and again after every fix, the parent builds the **kill matrix** with
`python3 ${CLAUDE_SKILL_DIR}/scripts/ledger.py build <ledger> <matrix>`. It writes one row per test,
one column per mutation (latest round's result), and each cell `K` (ran and failed), `-` (ran and
passed), or blank (did not run): E2E tests are skipped for mutations a unit test killed, so a blank
E2E cell means unknown, not "does not detect". It prints these lists:

- `zero_kill` — tests that ran against at least one mutation and killed none;
- `subsumed` — tests whose kills, among the mutations both tests ran against, are non-empty and
  all killed by another single test (`by`);
- `equal_pairs` — two tests that killed exactly the same mutations; treat each like a subsumed test;
- `sole_killers` — for each mutation, the one test that killed it, if only one did;
- `survived` and `errors` — mutations no test killed, and mutations whose run errored.

The matrix is a detection signal, not a verdict. The mutations sample only the diff (at most a few
dozen), so a zero-kill or subsumed test may still check something no mutation touched. It never
assigns a priority on its own.

Each round:

1. **Detect** — Launch one subagent with the scope, intent, the test files of the target, the
   ledger, and the kill matrix with its lists. It reads the tests and returns facts for each
   suspected test: what it asserts, which other test checks the same thing, and which ledger
   mutations it killed. Tell it which tests the task added. It must read every zero-kill and
   subsumed test, and say for each whether the reading confirms the matrix (same input class and
   same assertions as the subsuming test, or no observable assertion) or finds something the
   mutations did not cover.
2. **Triage** — Same rules as the gap loop, with the prune criteria. A matrix signal counts as
   evidence only together with the reading: zero kills alone is not P1 ("cannot fail" still needs
   the reading), and a subsumed test is P2 only when the reading confirms the same input class and
   assertions. Never remove a sole killer: it is the only test that detects that mutation. Mark each
   finding on a pre-existing test as **candidate**: it goes to the report and does not count toward
   the stop check.
3. **Stop check** — If no P1 or P2 on task-added tests remains, end the loop. If this was round 5,
   end the loop and report the rest.
4. **Fix** — For each P1/P2 on a task-added test, delete it, merge it into the test it duplicates, or
   rewrite it to assert behavior. Before each removal, run
   `python3 ${CLAUDE_SKILL_DIR}/scripts/ledger.py check-removal <ledger> --remove <test>...` with
   every test removed so far in this round plus this one; it must print no `orphaned` mutation, so
   every mutation the test killed is still killed by a test that stays. Then guard against reopening gaps: in the copy,
   re-run every ledger mutation that the changed test killed. If any now survives, revert that change
   and record the finding as kept, with the mutation id as the reason. Record the re-runs in the
   ledger as a new round and rebuild the matrix.

## 5. Final verification and report

Run the unit and E2E commands in the working tree. Confirm the code under test, the branch, and the
index are unchanged. Stop servers you started. Leave the run directory in place; the report gives
its path, and the scratchpad's or the system's temporary-file cleanup removes it.

Report:

- the mode, which loops it skipped, and the run directory's path;
- base, intent source, target, and the commands used (and whether coverage was measured or read);
- per loop that ran: rounds run, and why it stopped (no P1/P2, or round limit);
- in `prune` mode, surviving mutations from the mutation pass as "gaps seen, not addressed";
- tests added or strengthened, each with the ledger id or coverage gap it closes;
- tests removed, merged, or rewritten, each with its finding;
- candidates on pre-existing tests, with evidence, for the user to decide;
- remaining P1/P2 when a loop hit the limit, and all P3 in one short list;
- the mutation ledger summary: killed, survived, and survivors judged equivalent with the reason;
- the kill matrix summary: zero-kill, subsumed, and sole-killer tests, and for each zero-kill or
  subsumed test whether the reading confirmed it;
- E2E mutation skipped and why, if it was;
- any real bug found in the code under test;
- confirmation that nothing was committed or staged.
