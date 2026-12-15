---
name: polish
description: Run the post-implementation quality pass on the task-owned changes in the working tree; a static quality scan, simplify, comment optimization, test optimization, a principles review, and high-level code-review, then verify and apply warranted fixes and report the uncommitted result. Use after implementing a change, directly or from /flow:build, when the user says "/flow:polish", "self-review this", "polish this" or "review and fix my work"; do not use for a read-only review, to commit, push, or post review comments.
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/scope.py:*)
---

# Polish

Carry implemented, uncommitted work through static scanning, simplification, comment optimization, test optimization,
a principles review, defect review, and verified fixes. Leave the result in the working tree for the user to inspect.

Run each `python3` script command in this skill exactly as written, as a Bash call of its own, with no
variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a
permission prompt.

## Boundaries

- Invoking this skill is explicit authorization for the parent agent to apply verified, in-scope
  fixes to the task-owned changes. It does not authorize reviewer subagents to edit. For this
  workflow only, that
  up-front authorization replaces `/code-review`'s usual requirement to wait for a separate
  follow-up request before applying fixes.
- Never commit, amend, stage, push, create or switch branches, open a pull request, or discard
  existing changes. These actions require a separate user request.
- Edit only task-owned changes. Report useful but out-of-scope work instead of absorbing it.
- Run every step below. Skip one only when its own skip condition applies; a change being small or
  simple is not a skip condition. The final report names, for each step, whether it ran or which
  condition skipped it. The skip conditions are the step table in step 1, step 2's adoption check,
  step 5's test command, `/flow:comment-optimize` stopping on its own when there are no comments in
  scope, and `/flow:test-essentials` skipping on its own when the changes give it nothing to test.

## 1. Establish the review scope

Resolve three inputs. A calling skill passes them explicitly; otherwise derive them as described.

- **Base** — the commit that predates the task. Run
  `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/scope.py`, adding `--base <rev>` when a caller passed a
  base. Run it even when a caller passed the base, because its `kinds` decide the steps below. It
  prints `base` (`HEAD` on the default branch, otherwise the merge-base with the remote default
  branch), the changed `files` with their changed lines in `hunks`, `untracked`, and `kinds`. When it
  exits non-zero, or its `warnings` list is not empty, ask the user for the base and run it again
  with `--base`. State the chosen base.
- **Intent** — the implementation plan, or the request the change answers. Without a plan, review
  against the evident intent of the change and the user's request, and treat any fix that would
  change intended behavior as out of scope.
- **Excluded changes** — paths or hunks between the base and the working tree that the task does not
  own, such as pre-existing user changes carried onto the branch.

Read applicable `CLAUDE.md` files. The task-owned changes are scope.py's `files` and `untracked`,
minus the excluded changes. Stop when there are none, or when ownership cannot be determined safely.

Identify the project's formatter, static checks, and tests that cover the task-owned changes, for
rerunning after each round of edits.

### Step table

scope.py's `kinds` gives, for each changed or untracked path, the kinds of its added and deleted
lines: `comment` (a comment or blank line), `code`, `test`, `doc` or `config`. Over the task-owned
paths, A is the union of `added`, D the union of `deleted`, and Changed is A ∪ D. Leave out a path
that is excluded as a whole, and count a path with only some hunks excluded in full: counting too
much only runs more steps. A task-owned path missing from `kinds`, or every task-owned path when
the `kinds` field is missing, counts as added `code`.

Steps 3–7 run when their row holds. Otherwise skip the step and record A and D for the final
report:

| Step | Runs when |
|---|---|
| 3. Simplification pass | `code` or `test` in Changed |
| 4. Comment optimization | `comment`, `code` or `test` in A |
| 5. Test optimization | `code` or `test` in Changed, and the project has a command that runs tests |
| 6. Principles review | `code` in Changed |
| 7. Defect review, closing pass included | `code`, `test`, `doc` or `config` in Changed |

Step 4 runs on added `code` and `test` lines too, because a trailing comment such as
`x = 1  # note` sits on a line classified as code.

Steps 3–6 edit files, and their edits are task-owned. So before each of steps 4, 5, 6 and 7, run
scope.py again with the same base and recompute A and D with the same excluded changes. The command
is `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/scope.py --base <base>` for each rerun.

## 2. Static quality scan

Run fallow only when the project has adopted it: fallow is a dependency in the repository root's
`package.json`, and the project has a fallow config. Otherwise record which condition failed for the
final report and continue; do not fall back to a fallow on `PATH`, because its defaults do not know
the project's entry points, generated code, or thresholds.

Invoke fallow through the project's package manager, chosen by lockfile: `pnpm exec fallow` for
`pnpm-lock.yaml`, `yarn fallow` for `yarn.lock`, `npx --no-install fallow` for `package-lock.json`.
Below, `<fallow>` stands for that prefix. Run each command on its own, without pipes, redirection,
or `&&`, so the sandbox exclusion for the package manager still applies.

1. Confirm the config with `<fallow> config`. A config is loaded when stderr contains a
   `loaded config: <path>` line; without it, skip the scan.
2. Run `<fallow> audit --base <base> --format json --quiet`. Exit 0 means pass or warn, and exit 1
   means a fail verdict; any other code means the scan itself failed. Record the error and residual
   risk, and continue.

Use only findings marked `"introduced": true`; the rest predate the task. Treat them as candidates,
not confirmed defects:

- Drop findings that belong to excluded changes.
- Before acting on an unused-code finding, confirm it with `<fallow> dead-code --trace <file>:<export>`;
  drop it when the export is reached in a way fallow cannot see.
- A `fail` verdict does not stop the workflow. Carry the remaining findings into the
  simplification pass.

## 3. Simplification pass

Invoke `/simplify` and follow it completely. Target only the task-owned changes and pass the intent,
plus the remaining static-scan findings, as focus context. Let it apply only verified,
behavior-preserving improvements. Keep excluded changes out of its cleanup targets.

Skip it when the step table says so.

Run the relevant checks again after simplification. If simplification exposes a correctness issue,
fix it as a defect within the intent rather than disguising a behavior change as cleanup; report it
instead when the fix needs a product or architecture decision.

## 4. Comment optimization

Rerun scope.py first (step 1), and skip this step when the step table says so. Otherwise invoke
`/flow:comment-optimize` and follow it completely, without `--dry-run` and without paths. Pass the
base and excluded changes from step 1; its target is the comments added or changed in the task-owned
changes after simplification. It stops on its own when there are none; record that for the final
report.

Run it after `/simplify`, which may move or rewrite code a comment describes, and before
`/flow:test-essentials`, so the tests it writes to replace comments go through test pruning. The
comments, code, and tests it changes are task-owned changes for the rest of this workflow. Keep its
list of comment-replacing tests, its patch path, its proposed function extractions, and any possible
bugs it reports (comment and code disagreeing) for the steps below and the final report.

A possible bug it reports is a defect candidate: verify it, then fix it within the intent as in
step 3, or report it when the fix needs a product or architecture decision.

## 5. Test optimization

Invoke `/flow:test-essentials` and follow it completely. Pass the base, intent, and excluded changes from
step 1 so it does not derive them again, and the comment-replacing tests from step 4; its target is
the task-owned changes after simplification and comment optimization. The tests it adds or edits
are task-owned changes for the rest of this workflow.

Rerun scope.py first (step 1), and skip this step when the step table says so; when the missing
test command is the reason, record that instead of A and D. `/flow:test-essentials` may still skip
itself, for example when the only `code` is a file no test can exercise; record its reason.

A real bug it finds in the code under test is a defect: fix it within the intent as in step 3, or
report it when the fix needs a product or architecture decision.

## 6. Principles review

Invoke `/flow:principles` with `review --base <base>` and follow its review mode. Pass the intent
and excluded changes; its target is the task-owned changes after simplification, comment
optimization, and test optimization. Run it once.

Limit it to the principles the earlier steps do not cover: `model-the-domain`,
`boundary-discipline`, `type-system-discipline`, `make-operations-idempotent`,
`separate-before-serializing-shared-state`, and `fix-root-causes`. Leave out `laziness-protocol`,
`subtract-before-you-add`, and `minimize-reader-load` (step 3 covers them) and
`test-behavior-not-implementation` (step 5 covers it).

Rerun scope.py first (step 1), and skip this step when the step table says so.

The review itself is read-only. After it returns, verify each finding before editing:

- Apply `must` and `should` findings that are attributable to the task and fixable within the intent.
- Take a `consider` finding only when the change is small and clearly within the intent.
- Never apply a finding that changes the intent's design, architecture, data contracts, or scope,
  even when a principle argues for it. Retain it for the final report with the principle and the
  reason.

Rerun the affected checks after applying fixes.

## 7. Defect review

Rerun scope.py first (step 1), and skip this step, closing pass included, when the step table says
so. Otherwise invoke `/code-review` and follow it completely at level `high` (pass `high` as the
skill argument; do not rely on the level reused from a previous invocation). Review the complete
task-owned changes after simplification, comment optimization, test optimization, and the principles review, including the tests and fixes they added. Supply the intent and the base
as review criteria, and require findings to be attributable to the task-owned changes rather than
excluded ones.

The code-review pass itself remains read-only. After its final report returns, resume this skill and
independently verify each item before editing:

- Check every finding against the code. Fix each one the code confirms that is attributable to the
  task and can be corrected within the intent.
- Investigate a finding the code neither confirms nor refutes when a safe, proportionate check can
  resolve it. Never treat an unresolved hypothesis as a confirmed defect.
- Do not apply an item that conflicts with repository evidence, exceeds the intent, requires a new
  product or architecture decision, or risks overwriting user work. Retain it for the final report
  with the concrete reason.

After fixes, inspect the full task-owned diff and rerun affected checks. If review fixes materially
changed control flow, contracts, persistence, concurrency, security, or test coverage, run one
focused closing `/code-review` pass at level `high` on the revised task-owned changes. Apply safe in-scope findings
from that pass directly, then verify them locally; do not start an unbounded review loop. Report any
remaining item that cannot be resolved safely.

## 8. Final verification and report

Confirm that no excluded change was modified, nothing was staged or committed, and the active branch
is unchanged. Run the strongest safe, relevant final checks available. If the static quality scan
ran, run it again: simplification and review fixes can orphan exports or add duplication. Resolve
new in-scope findings with the same verification, or report them.

Report concisely. A step skipped by the step table names the A and D it was decided on, for
example `A=[comment] D=[comment]; step 6 needs code`.

- the base, intent source, and excluded changes;
- static quality scan result: skipped with its reason, or findings resolved and remaining;
- simplification result: skipped with its reason, or the meaningful improvements `/simplify` applied;
- comment optimization result: skipped with its reason, or the patch path, comments deleted, fixed,
  and replaced by tests or code (counts by reason), proposed function extractions, and possible
  bugs with how each was resolved;
- test optimization result: skipped with its reason, or tests added, removed, and rewritten;
  off-list tests flagged for the user to decide; critical gaps left over the caps;
- principles review result: skipped with its reason, or the principles checked, findings applied,
  and findings retained with the principle and reason;
- defect review result: skipped with its reason, or the `/code-review` findings fixed;
- every review item not applied, with evidence and reason;
- validation commands and results, including skipped checks and residual risk;
- confirmation that the changes remain uncommitted.

Do not claim completion when a verified in-scope defect remains unresolved.
