---
name: build
description: Validate and implement a prepared plan from a GitHub issue, local document, or conversation on a dedicated task branch; verify the work, run /flow:polish, and report the uncommitted result. Use when the user says "/flow:build", "implement this plan" or "implement issue #N"; do not use to create the plan, commit, push, or open a pull request.
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py:*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/stage.py:*)
---

# Build

Carry an approved or otherwise authoritative implementation plan through code, verification, and
polish. Leave the resulting changes in the working tree for the user to inspect.

Run each `python3` script command in this skill exactly as written, as a Bash call of its own, with no
variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a
permission prompt.

## Boundaries

- Treat the supplied plan as the source of truth for product behavior, architecture, and scope.
  Resolve routine implementation mechanics from repository evidence, but do not silently redesign
  the plan.
- If the plan is absent or not implementation-ready, stop and identify the missing decisions.
  For a GitHub issue without a plan, stop with `/flow:plan` as the step to run first, unless the
  user has explicitly said to proceed without one (step 1).
- If the plan conflicts with the current repository, distinguish a stale factual detail from a
  material product or architecture decision. Correct the former using verified repository evidence;
  ask the user about the latter before editing affected code.
- Create exactly one dedicated task branch as described below unless the user explicitly directs
  reuse of an existing task branch. Never commit, amend, stage, push, create additional branches or
  a pull request, edit the issue, or discard existing changes. These actions require a separate
  user request.
- Keep all edits within the plan and directly necessary tests or documentation. Report useful but
  out-of-scope work instead of absorbing it into the implementation.

## 1. Resolve the plan and baseline

Identify the repository and the exact plan from an issue number or URL, a local file, or the
conversation. Do not assume that an issue number belongs to a repository when more than one
repository is plausible. Whatever the plan source, note the repository's default branch for step 6
(`gh repo view <owner/repo> --json nameWithOwner,defaultBranchRef`). For a GitHub issue, fetch the
title and URL read-only, and read the body
through a file, so it reaches the script unchanged:

```bash
curl -sS --fail-with-body -H "Authorization: Bearer $(gh auth token)" \
  -o <issue.json> https://api.github.com/repos/<owner>/<repo>/issues/<number>
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py extract <issue.json> <body.md>
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py read <body.md>
```

Put the files in the session's scratchpad. Stop and report when `curl` or `extract` fails. `read`
prints the sections under either Japanese or English headings. The plan is its `plan.text` (the
managed `<!-- implementation-plan:start -->` block). When `completion_criteria` is null, find the
completion criteria by reading the body, and say so.

Then check that the issue's earlier step is done, reusing the same response file:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/stage.py --repo <owner/repo> --for build --issue <number> --issue-file <issue.json>
```

When the script fails, stop and report its message. When `missing` is empty, the issue has a plan. Otherwise it holds one `plan` entry:

- `skippable` false: the plan markers are malformed. Report it and stop, even when the user said to proceed.
- `skippable` true: the issue has no plan. Stop, and name `/flow:plan <number>` as the step to run
  first. When the user has explicitly said to proceed without a plan, in the arguments, earlier in
  the conversation, or in reply to this stop, continue instead: the issue body is the plan source,
  step 2's readiness gate still applies, and the final report names the skipped step.

A plan from a local document or the conversation has no such check.

Read applicable `CLAUDE.md` files. Confirm that the working directory is a Git worktree, then inspect
status, staged changes, unstaged changes, and untracked files before editing. Record which paths and
diff hunks predate this task, along with the starting `HEAD`. All pre-existing changes are user-owned,
including changes in files the plan also touches; preserve them and stop for clarification if safe
ownership cannot be determined.

Trace the planned files, symbols, call sites, tests, and project commands far enough to confirm that
the plan still maps to the code. Ask only about unresolved choices that can materially change observable behavior,
public interfaces, data ownership, architecture, migration safety, security, or scope.

## 2. Gate implementation readiness

Evaluate the plan against the issue or request and the current repository before creating a branch
or editing files. The plan is implementation-ready only when another capable implementation agent
could execute it without inventing product behavior or making an unapproved architecture decision.
Check that it provides, where applicable:

- a concrete intended outcome and observable acceptance behavior;
- clear scope boundaries and compatibility expectations;
- affected components, ownership, entry points, or enough verified repository anchors to locate
  them without guessing;
- non-obvious behavior, API or data contracts, error handling, boundary cases, and state changes;
- ordered implementation units and dependencies when sequencing matters;
- tests and validation that demonstrate the requested behavior rather than only exercising files;
- migration, configuration, generated-artifact, external-service, security, and rollback details
  when those concerns are present;
- no unresolved `TBD`, mutually inconsistent instruction, or decision deferred to the implementer.

Classify the result:

- **READY** — implementation can proceed as written.
- **READY WITH MECHANICAL CORRECTIONS** — only stale paths, renamed symbols, commands, or equivalent
  factual details need correction, and repository evidence determines the correction uniquely.
  Record each correction and proceed without rewriting the plan's intent.
- **NOT READY** — a missing or contradictory detail could change behavior, architecture, data,
  security, migration safety, or scope. Report the exact gap and ask a focused question. Do not
  create a branch or edit implementation files until the decision is resolved and the gate is run
  again.

Do not reject a concise plan merely because it lacks sections irrelevant to the change. Conversely,
do not pass a long plan whose detail still leaves a material decision to the implementer.

## 3. Create the task branch

After the readiness gate passes and before the first implementation edit, determine the intended
base from the user's request and repository state. Do not fetch, pull, rebase, or update the base
implicitly. If the current `HEAD` is not a safe or unambiguous base, ask the user before creating the
branch.

Inspect `CLAUDE.md`, contributing documentation, and existing branch names for a naming convention.
Follow a verified repository convention when one exists. Otherwise use a short lowercase
kebab-case name in this form:

- Issue-based work: `<type>/<issue-number>-<summary>`
- Other plan sources: `<type>/<summary>`

Choose `type` from the actual work, such as `feat`, `fix`, `docs`, `refactor`, `test`, or `chore`.
For issue-based work, the branch name must contain the issue number as a distinct numeric token; do
not rely on the title alone. Keep the summary specific and remove punctuation that is unsafe in Git
references.

Check local and already-known remote refs for collisions before creation. Create one new branch from
the intended base with `git switch -c <branch-name>` and verify both the active branch and unchanged
starting `HEAD`. Invocation of this skill authorizes that one branch creation. If the desired branch
already exists, do not overwrite, reset, or silently reuse it; ask whether to reuse it or choose a
new name.

Do not carry unrelated pre-existing changes onto the new task branch without the user's explicit
direction. If the baseline is dirty and those changes are not clearly part of the same task, stop
before branch creation and explain what would be carried across. Never stash, clean, reset, or
discard them to make branch creation convenient.

## 4. Implement the plan

Implement in the parent agent so concurrent workers cannot race on the shared working tree. Use
subagents only when another loaded skill explicitly requires them.

Before the first unit, invoke `/flow:principles` and use it in apply mode, limited to the
principles that govern implementation detail: `fix-root-causes`, `boundary-discipline`,
`type-system-discipline`, and `build-the-lever`. The approved plan outranks the principles. When a
principle argues for a different design, data contract, or scope than the plan, do not redesign;
implement the plan and record the conflict for the handoff report.

Work in small, coherent implementation units. For each unit:

1. Re-read the current target and the relevant established pattern immediately before editing.
2. Make the smallest complete change that delivers the planned behavior, including directly related
   tests, types, migrations, configuration, or documentation required by the plan.
3. Inspect the diff for accidental churn and run the narrowest safe check that can expose mistakes
   in that unit.

Follow repository conventions and reuse existing abstractions when they fit. Do not add speculative
flexibility, unrelated cleanup, compatibility shims, dependency upgrades, or generated artifacts
unless the plan or repository workflow requires them. Never weaken tests merely to obtain a pass.

After all units are complete, run the relevant formatter in path-scoped mode where possible, static
checks, and focused tests. Expand to the repository's standard validation commands when their cost
and side effects are proportionate. If a command is unavailable, unsafe, or too expensive, record
the reason and residual risk.

## 5. Run polish

Polish is mandatory and occurs only after the initial implementation passes its available
checks.

Invoke `/flow:polish` and follow it completely. Pass the captured starting `HEAD` as the base, the
implementation plan with the issue's completion criteria as the intent, since the criteria stand
outside the plan block, and any pre-existing user changes carried onto the task branch as excluded
changes. This skill's invocation already covers the fixes `/flow:polish` applies.

If `/flow:polish` reports a correctness issue whose fix needs a plan-level decision, handle it in the
implementation phase or ask the user; do not let it pass as a reported leftover.

## 6. Final verification and handoff

Compare the final working tree with the captured baseline and the implementation plan. Apply
`prove-it-works` from `/flow:principles`: confirm each plan item against the real behavior or
value, not against a passing compile or a self-report. Confirm that
every plan item is implemented or explicitly accounted for, no unrelated file was changed by this
task, the task branch is still active, and no commit was created.

Report concisely:

- the plan source, readiness verdict, and any mechanical corrections;
- the task branch name, whether it was created or explicitly reused, and implemented behavior;
- task-owned files changed;
- validation commands and results, including skipped checks and residual risk;
- the principles that changed an implementation choice, and any principle that conflicted with the
  plan and was set aside;
- the `/flow:polish` report: static quality scan, simplifications, comment optimization, test
  optimization, principles review, review fixes, the fixes no review has seen, the untested
  behaviors, and every item not applied with its reason and whether it still needs a decision;
- any plan item left incomplete or blocked;
- the step skipped in step 1, when the user said to proceed without a plan;
- confirmation that the changes remain uncommitted;
- the next step, from the stage: run
  `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/stage.py --repo <owner/repo> --default-branch <default>`, with the default branch from step 1. When its `need` is not empty, fetch every entry in the same turn, each into its own file in the session's scratchpad, with `curl -sSL --fail-with-body -H "Authorization: Bearer $(gh auth token)" -o <file> "<url>"`, then run it again adding `<flag> <file>` for each entry. When `curl` or the script fails here, report the failure as the next step being unknown. Report the stage and its `next`;
  on a task branch with uncommitted changes this is `uncommitted` → `/flow:commit`.

Do not claim completion when required work or a verified in-scope defect remains unresolved. A `nit`
that `/flow:polish` left unfixed under its conditions does not count as one.
