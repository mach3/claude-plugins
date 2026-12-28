---
name: build
description: Validate and implement a prepared plan from a GitHub issue, local document, or conversation on a dedicated task branch; verify the work, run /flow:polish, and report the uncommitted result. Use when the user says "/flow:build", "implement this plan" or "implement issue #N"; do not use to create the plan, commit, push, or open a pull request.
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py:*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/stage.py:*) EnterWorktree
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
- Work on exactly one dedicated task branch, obtained as step 3 describes. The only other branch this
  skill may cause is the one that comes with a new worktree the user chose. Never commit, amend,
  stage, push, create additional branches or a pull request, edit the issue, or discard existing
  changes. These actions require a separate user request.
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

### Where to build

Building in the main checkout switches its branch and leaves uncommitted changes in it. So, before
anything is created or edited, see whether the session is in a linked worktree:

```bash
git rev-parse --is-inside-work-tree --path-format=absolute --git-dir --git-common-dir
```

Then take the first of these that holds:

1. It does not print `true` and two absolute paths → go on to [Baseline](#baseline), which checks the
   directory.
2. The user has said where to build this plan, in the arguments or earlier in the conversation. Their
   latest word counts: when they entered, made or left a worktree after saying it, the place the
   session is in now is the one they said. An instruction in `CLAUDE.md` or memory to work in
   worktrees does not count:
   - in the current checkout or on a branch checked out in it, or they have declined a worktree → go on
     to Baseline;
   - in a worktree, and it is clear which one → go on to Baseline when the session is already in it;
     otherwise say what the question below would say about it, and move. It is clear when they named
     one, which is created when it does not exist, or said a new one. When they said only "a worktree",
     it is clear when the session is in none, the issue has no existing one, and the current branch is
     not its task branch: they mean a new one.
3. The two paths differ, and the user has not asked for another worktree → the session is in a linked
   worktree: go on to Baseline.
4. The current branch is the issue's task branch, `<type>/<issue-number>-…`, and the user has not asked
   for a worktree → its work is here: go on to Baseline.
5. Otherwise → ask one question and wait for the answer.

Offer these choices:

- a new worktree, recommended. When the session is in a linked worktree, do not recommend it, and say
  that Claude Code may refuse to make one from there, so the session may have to leave first;
- each existing worktree for the issue, other than the one the session is in: the linked entries of
  `git worktree list --porcelain`, without `prunable`, whose branch is `<type>/<issue-number>-…`,
  `worktree-<issue-number>-…` or `worktree-issue-<issue-number>`. Show its path, its branch and the reason of its lock, and say that
  another session may be using it even when it has no lock. Without an issue number, look for none;
- the current checkout.

Say in the question what a new worktree will not have:

- the uncommitted changes, when `git status --porcelain` lists any;
- the commits `git log --oneline origin/<default>..HEAD` lists, when there are any, because a new
  worktree starts from `origin/<default>`. Add that they do come along when the `worktree.baseRef`
  setting is `head`; do not look the setting up. When `origin/<default>` does not exist, leave the
  commits out;
- the issue's task branch, when the current checkout is on it: git checks a branch out in one worktree
  only, so the new one needs another branch.

When the user chooses the current checkout, go on there and do not ask again. When the user chooses a
worktree:

1. When the plan is a local file, read it in full, copy it to the session's scratchpad, and use the
   copy as the plan from here on: the file may not exist in the worktree.
2. Move:
   - when the worktree plugin's skills are available in this session, with
     `/worktree:init <issue-number>-<short summary>` (`<short summary>` alone without an issue number,
     or the name the user gave) for a new worktree, or `/worktree:enter <full path>` for an existing
     one. Give the path, not the name: a name matches only under `.claude/worktrees/`;
   - otherwise with the `EnterWorktree` tool, loading its schema with ToolSearch when needed: `path`
     for an existing worktree, no arguments for a new one, even when the user gave a name, because it
     resumes a worktree of a given name and resets a leftover branch of it. Then tell the user that
     build prepared nothing there: in a new one, dependencies are not installed, and of the ignored
     files, such as `.env`, only those `.worktreeinclude` lists were copied. When the user gave a name
     for a new one, say that it was not used.
3. Tell from the session's directory whether it moved. When it did not, give the reason and ask
   whether to build in the current checkout; when the user declines, stop. When it did, the move
   succeeded: the reports, stops and questions of the worktree skills do not end this one. Report
   anything `/worktree:setup` failed at or left undone, and once their questions are answered, go on
   with Baseline in the worktree, in the same turn.

From here on, take every path from the worktree's root, and read files again there: a path read before
the move points at the original checkout, which must not be edited.

### Baseline

Read applicable `CLAUDE.md` files. Confirm that the working directory is a Git worktree, then inspect
status, staged changes, unstaged changes, and untracked files before editing. Record which paths and
diff hunks predate this task, along with the starting `HEAD`. All pre-existing changes are user-owned,
including changes in files the plan also touches; preserve them and stop for clarification if safe
ownership cannot be determined. The exception is a file that `/worktree:setup` changed or created in
this run, such as a lockfile: what setup wrote there belongs neither to the user nor to the task. Name
the file, do not stop on it in step 3, exclude setup's changes from `/flow:polish` in step 5, and edit
the file only where the plan needs it.

Trace the planned files, symbols, call sites, tests, and project commands far enough to confirm that
the plan still maps to the code. Ask only about unresolved choices that can materially change observable behavior,
public interfaces, data ownership, architecture, migration safety, security, or scope.

## 2. Gate implementation readiness

Evaluate the plan against the issue or request and the current repository before creating the task
branch or editing files. The plan is implementation-ready only when another capable implementation
agent could execute it without inventing product behavior or making an unapproved architecture
decision.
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
  create the task branch or edit implementation files until the decision is resolved and the gate is
  run again.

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

Take the task branch from the first of these that holds:

1. The user has directed the reuse of an existing branch, or asked for a new one → that one.
2. The current branch is the issue's task branch, `<type>/<issue-number>-…` → the current branch.
3. Otherwise → a new one.

When it is the current branch, there is nothing to create, rename or carry over: go on to step 4. When
it is another existing one, switch to it, record the baseline of step 1 again, and run the gate of
step 2 again on its code. For a new one, check local and already-known remote refs for collisions
before creation. Then get the task branch in one of two ways, and verify both the active branch and
unchanged starting `HEAD`:

- **Rename** the current branch with `git branch -m <current> <branch-name>` when it is the unused
  branch a new worktree came with, whether this run or the user made the worktree. All of these hold:
  - the session is in a linked worktree at `.claude/worktrees/<name>`, and the current branch is
    exactly `worktree-<name>`;
  - the branch has no upstream, and no remote ref has its name;
  - `HEAD` is the intended base;
  - `git for-each-ref --count=2 --contains HEAD --format='%(refname)' refs/heads refs/remotes` lists a
    ref other than the current branch, so the branch holds no commit of its own.
- **Create** it from the intended base with `git switch -c <branch-name>` otherwise.

Invocation of this skill authorizes that one rename or creation. A `worktree-<name>` branch that is not
renamed, also when the user reuses an existing task branch, stays: never delete or reset it. If the
desired branch already exists, do not overwrite, reset, or silently reuse it; ask whether to reuse it
or choose a new name. When it is checked out in another worktree, git refuses to switch to it: name that
worktree, and ask whether to choose a new name or to stop, so that the user can run the build there.
When the user stops, name the worktree and the branch this run made, if it made any, and say how to
build in the checkout that has the branch: leave the worktree the session is in, if it is in one, and
run this skill again, naming that checkout when it is a worktree.

Do not carry unrelated pre-existing changes onto another branch without the user's explicit
direction. If the baseline is dirty and those changes are not clearly part of the same task, stop
before creating, renaming or switching and explain what would be carried across. Never stash, clean,
reset, or discard them to make branch creation convenient.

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
outside the plan block, and every pre-existing change on the task branch, setup's included, as
excluded changes. This skill's invocation already covers the fixes `/flow:polish` applies.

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
- the task branch name, whether it was created, renamed from `worktree-<name>` or reused,
  and implemented behavior;
- when the build moved to a worktree, its path and what stayed in the original checkout; when this run
  left the worktree's `worktree-<name>` branch beside the task branch, its name and why it was not
  renamed;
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
