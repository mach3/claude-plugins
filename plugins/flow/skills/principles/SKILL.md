---
name: principles
description: 'Twenty-four engineering principles (ported from poteto''s pstack, MIT) that steer judgment while designing, implementing, refactoring, debugging, testing, migrating, measuring, and delegating. Two modes: (1) apply (default) - consult the matching principle before deciding, then name the principles that changed a choice in the reply; (2) review - check a diff or files against the principles and report findings only, never edit. Use when choosing data structures or types, integrating a new requirement into an existing design, a fix keeps failing, adding validation or error handling, writing or keeping a test, planning a migration or multi-step sweep, trusting a measured number, or when the user says "follow the principles", "review against the principles", "/flow:principles" or "/flow:principles review".'
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/scope.py:*)
---

# Engineering Principles

Judgment criteria, not a workflow. Each principle lives in `${CLAUDE_SKILL_DIR}/references/<name>.md`. Adapted from [pstack](https://github.com/cursor/plugins/tree/main/pstack) by Lauren Tan (MIT, see `${CLAUDE_SKILL_DIR}/LICENSE`); local adaptations are marked in the files.

Run each `python3` script command in this skill exactly as written, as a Bash call of its own, with no
variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a
permission prompt.

## Rules

- **Read the reference in full before you apply a principle.** The index below only says when a principle applies. The rule itself is in the reference file.
- **Name what changed.** In the reply, list each principle that shaped a decision and the specific choice it changed, e.g. "fix-root-causes: fixed the producer of the null instead of adding a guard in the consumer." Cite only principles whose reference you read this session. Skip the list when no principle changed anything.
- **CLAUDE.md wins.** When a principle conflicts with the user's or the project's CLAUDE.md (approval, commits, push, deletion, staging), follow CLAUDE.md and say which principle you set aside.
- **Do not force a principle.** Apply only those whose "when" matches the situation. A small, obvious change needs none.

## Modes

**apply** (default): Use the principles while doing the task. They change what you build, not what you report on. Edits happen as part of the task itself.

**review** (`review [--base <rev>] [target]`): Read-only. Target defaults to the uncommitted diff: run `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/scope.py --base HEAD` and review the `files` (changed lines are in `hunks`) and `untracked` it lists. With `--base <rev>`, run `scope.py --base <rev>` instead, so the target is everything from that commit to the working tree; a calling skill passes it together with any changes to leave out, and those are not reviewed. A path narrows it to that path, a commit range to `git diff <range>`, and a PR number to `gh pr diff <number>`.

1. Pick the principles whose "when" matches the change, and read their references.
2. For each violation, report: `file:line`, principle, what the code does, what the principle asks instead, and severity (`must` = breaks a principle in a way that causes bugs or debt now; `should` = worth changing; `consider` = judgment call).
3. Sort by severity. Report "no findings" per principle you checked rather than padding.
4. Do not edit files. Fixes go through the user's instruction.

## Index

**Core**

- [laziness-protocol](${CLAUDE_SKILL_DIR}/references/laziness-protocol.md) - Refactoring, sizing a diff, or tempted to add abstractions, layers, or signal threading.
- [foundational-thinking](${CLAUDE_SKILL_DIR}/references/foundational-thinking.md) - Before writing logic: core types and data structures, scaffold-vs-feature sequencing, what concurrent actors share.
- [redesign-from-first-principles](${CLAUDE_SKILL_DIR}/references/redesign-from-first-principles.md) - Integrating a new requirement into an existing design.
- [attack-the-premise](${CLAUDE_SKILL_DIR}/references/attack-the-premise.md) - Two or more fixes sharing one premise have failed the same gate.
- [subtract-before-you-add](${CLAUDE_SKILL_DIR}/references/subtract-before-you-add.md) - Sequencing an addition, refactor, or rewrite.
- [minimize-reader-load](${CLAUDE_SKILL_DIR}/references/minimize-reader-load.md) - Reviewing or shaping code that is hard to trace.
- [outcome-oriented-execution](${CLAUDE_SKILL_DIR}/references/outcome-oriented-execution.md) - Planned rewrites and migrations with explicit phase boundaries.
- [experience-first](${CLAUDE_SKILL_DIR}/references/experience-first.md) - Product, UX, or feature-scope tradeoffs, including the developer experience of an API.
- [exhaust-the-design-space](${CLAUDE_SKILL_DIR}/references/exhaust-the-design-space.md) - A novel interaction or architectural decision with no precedent in the codebase.
- [build-the-lever](${CLAUDE_SKILL_DIR}/references/build-the-lever.md) - Any non-trivial edit, migration, analysis, or check that a script or codemod could do or prove.

**Architecture**

- [model-the-domain](${CLAUDE_SKILL_DIR}/references/model-the-domain.md) - Stateful logic, heavy branching, or a shape assumption repeated across files.
- [boundary-discipline](${CLAUDE_SKILL_DIR}/references/boundary-discipline.md) - Wiring validation, error handling, or framework adapters.
- [type-system-discipline](${CLAUDE_SKILL_DIR}/references/type-system-discipline.md) - Designing types or a signature in a typed language.
- [make-operations-idempotent](${CLAUDE_SKILL_DIR}/references/make-operations-idempotent.md) - Commands, lifecycle steps, or loops that run amid crashes, restarts, and retries.
- [migrate-callers-then-delete-legacy-apis](${CLAUDE_SKILL_DIR}/references/migrate-callers-then-delete-legacy-apis.md) - A new internal API while old callers still exist (only without external users).
- [separate-before-serializing-shared-state](${CLAUDE_SKILL_DIR}/references/separate-before-serializing-shared-state.md) - Concurrent actors might write the same file, branch, key, or object.

**Verification**

- [prove-it-works](${CLAUDE_SKILL_DIR}/references/prove-it-works.md) - After a task, before declaring it done.
- [fix-root-causes](${CLAUDE_SKILL_DIR}/references/fix-root-causes.md) - Debugging.
- [sequence-verifiable-units](${CLAUDE_SKILL_DIR}/references/sequence-verifiable-units.md) - Multi-step work and how commits and PRs are ordered.
- [test-behavior-not-implementation](${CLAUDE_SKILL_DIR}/references/test-behavior-not-implementation.md) - Writing, changing, or keeping a test.
- [explain-the-number](${CLAUDE_SKILL_DIR}/references/explain-the-number.md) - Before measuring, and before trusting, reporting, or acting on a measured number.

**Delegation**

- [guard-the-context-window](${CLAUDE_SKILL_DIR}/references/guard-the-context-window.md) - Large outputs, long files, repeated reads, fan-out planning.
- [never-block-on-the-human](${CLAUDE_SKILL_DIR}/references/never-block-on-the-human.md) - Tempted to ask "should I do X?" on reversible work (bounded by CLAUDE.md approval rules).

**Meta**

- [encode-lessons-in-structure](${CLAUDE_SKILL_DIR}/references/encode-lessons-in-structure.md) - Writing the same instruction a second time, or seeing a recurring correction.
