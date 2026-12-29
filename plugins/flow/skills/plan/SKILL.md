---
name: plan
description: Investigate a GitHub issue and its codebase, resolve specification ambiguity with the user, produce a decision-complete implementation plan, validate it with a lower-tier model, file split-off issues through /flow:issue when scope is carved out, revise any issue text the plan's decisions contradict, and write the approved plan and revisions to the issue body. Use when the user says "/flow:plan <issue>", "plan this issue" or "add an implementation plan"; do not use to implement the issue.
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py:*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/merge_issue_plan.py:*)
---

# Plan

Create a plan that a less capable implementation agent can execute without making product or architectural decisions. The human approval checkpoint is the quality gate between planning and implementation. Do not implement the issue while using this skill.

Run each `python3` script command in this skill exactly as written, as a Bash call of its own, with no
variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a
permission prompt.

## Non-negotiable Boundaries

- Inspect before planning. Mention only paths, symbols, commands, and conventions verified in the repository.
- Never resolve material ambiguity by guessing. Ask the user focused questions and incorporate their answers as recorded decisions.
- Do not leave `TBD`, "as appropriate", "if necessary", "decide during implementation", or equivalent decision handoffs in an approved plan.
- Review the complete draft with the specified lower-tier model before presenting it for approval.
- Show the complete plan and obtain explicit approval before editing the issue. The initial planning request is not approval of an unseen plan. New issues split off during planning are filed only through `/flow:issue` and its own approval (Step 3.1).
- Outside the managed implementation-plan markers, change only statements that contradict recorded decisions or verified facts (Step 4.5), and preserve every other byte. Never change issue text without showing the diff and obtaining approval of it.

## Issue sections

Issues use English or Japanese headings. This skill names the sections in English; the same section under its Japanese heading counts the same:

| key | English | Japanese |
|---|---|---|
| `summary` | Summary | 概要 |
| `background` | Background | 背景・経緯 |
| `changes` | Changes | 対応内容 |
| `out_of_scope` | Out of scope | 対象外 |
| `completion_criteria` | Completion criteria | 完了条件 |
| `verification` | Verification | 検証方法 |
| `notes` | Notes | 補足 |
| `plan` | Implementation plan | 実装計画 |
| `approach` | Approach | 方針 |
| `decisions` | Decisions | 確定した判断 |
| `files` | Files | 変更対象 |
| `steps` | Steps | 実装手順 |
| `tests` | Tests and verification | テスト・検証 |
| `risks` | Risks | リスクと対策 |

`issue_body.py read` finds them under either name, and under the other English names this repository's issues have used (for example `Files to change` or `Risks and mitigations`).

## 1. Resolve the Issue

Identify the issue from a number, URL, or unambiguous conversation context. Determine the repository explicitly; never guess between plausible repositories. Fetch the title, URL, labels, and milestone with a read-only GitHub command. Save the body byte-for-byte as `<original-body.md>` in the session's scratchpad, and read its structure:

```bash
curl -sS --fail-with-body -H "Authorization: Bearer $(gh auth token)" \
  -o <issue.json> https://api.github.com/repos/<owner>/<repo>/issues/<number>
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py extract <issue.json> <original-body.md>
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py read <original-body.md>
```

Do not read a body through `gh` with a pipe or redirect: in sandboxed projects that runs inside the sandbox and fails TLS verification. Stop and report when `curl` or `extract` fails. Step 7 compares against `<original-body.md>` to detect edits made by others during planning.

`read` prints the sections, the completion criteria, the existing plan block, and the body's `language`. When `completion_criteria` is null, find the criteria by reading the body, and say so. When `warnings` contains `markers`, the body's plan markers are malformed: report it and stop, because Step 7 cannot merge into such a body.

If the issue already contains a plan block, tell the user that the existing managed plan will be replaced. Do not treat the existing plan as authoritative without checking it against the current issue and code.

## 2. Investigate the Repository

Read applicable `CLAUDE.md` instructions and inspect the working tree without modifying it. Trace the issue through the actual codebase far enough to establish:

- current behavior and the relevant entry points
- exact existing files and symbols likely to change
- new files, with their intended locations and ownership
- existing implementations and conventions to follow
- data flow and interfaces across affected components
- dependency order, generated artifacts, migrations, configuration, or external services
- existing tests and the commands that validate the change
- scope boundaries, compatibility risks, and silent failure modes

Prefer repository evidence over generic conventions. Do not create a plan from the issue text alone when code is available.

## 3. Clarify Decisions

Separate facts, reasonable implementation mechanics, and decisions that require human authority. Ask the user before drafting a final plan when an ambiguity could change observable behavior, public interfaces, data ownership, architecture, migration safety, security, or scope.

Ask a small set of concrete questions, explain the consequence of each choice, and continue investigation where possible while waiting. Record each decision as the chosen option, the rejected alternatives, and a one-line reason (for example, `X is A (rejected: B, because …)`; in Japanese, `〜は A とする（B は不採用: 理由）`). If a required decision remains unanswered, offer to move that topic to a new issue and narrow this issue's scope so planning can continue (Step 3.1); if the user declines, stop with a planning blocker. Do not seek approval for an incomplete plan.

When a decision or an investigation finding overturns a premise stated in the issue body (for example, an approach listed in Changes is rejected, or Completion criteria names behavior that is out of scope), note the section, the contradicting statement, and the decision or evidence that overturns it. Step 4.5 consumes these notes.

Some branches depend on a fact that only implementation reveals, such as whether an existing caller relies on the current behavior. Do not hand these to the implementation agent as open questions. Write a conditional instruction that names the observable condition and the action for each outcome ("if X, do Y; otherwise do Z"), or specify a safe default that is reversible and stays within scope. If neither can be fixed without human authority, treat the branch as a planning blocker.

## 3.1. Spin Off Issues

Planning sometimes shows that part of the work belongs in a separate issue: a coherent part of the plan can ship independently, or a problem would block this issue unless handled elsewhere. Follow this procedure whenever that need arises, in Step 3, 3.5, 5, or 6.

Whether to spin off is a scope decision. Put it to the user as a Step 3 question; never decide it alone. File the new issue only after the boundary is settled: what stays in this issue and what moves. Filing before that leaves the new issue's body to be rewritten later.

Invoke `/flow:issue` to draft, approve, and file the new issue; do not run `gh issue create` from this skill. Pass it:

- the parent issue's number and URL, so its Background or Notes links back (for example, `Split off from #M`);
- the scope that moves to the new issue;
- why it was split off;
- the dependency on this issue's plan: whether either issue must wait for the other.

Record the new issue's number and URL, then resume planning. Record the split in Decisions (Step 4); Step 4.5 removes the moved scope from this issue's body and links the new issue.

If the plan is later abandoned or not approved, do not close issues filed here; list them in the report and leave the decision to the user.

## 3.5. Red-team the Approach

Run this step only when the plan makes a non-trivial design choice (viable alternatives existed and one was chosen) or touches irreversible operations, shared components, public interfaces, or data ownership. Skip it for mechanical changes and say so in the approval report.

Once the approach, recorded decisions, and change targets are settled, invoke `/flow:redteam` on exactly that material as plain text — not on implementation steps, which Step 5 covers. Run it once; never loop.

Handle every `critical` or `major` finding in one of three ways before drafting steps, and record which:

- a factual error → reject it with repository evidence;
- an approach flaw with an evident fix → correct the approach;
- a design trade-off → put it to the user as a Step 3 question and record the answer.

Treat `minor` findings as optional; take them only when they prevent silent divergence or scope drift.

## 4. Draft an Implementation-ready Plan

Write the plan in the issue's `language` from Step 1, with that language's headings (see [Issue sections](#issue-sections) and the field names below). Keep the plan concise enough to scan but explicit enough that `sonnet` can implement it in auto mode without asking the user for design decisions.

Before drafting, invoke `/flow:principles` and use it in apply mode, limited to the principles that shape a plan: `foundational-thinking`, `model-the-domain`, `redesign-from-first-principles`, `subtract-before-you-add`, `migrate-callers-then-delete-legacy-apis`, `outcome-oriented-execution`, `make-operations-idempotent`, and `sequence-verifiable-units`. Read only those whose condition matches the issue.

- Record each choice a principle changed in Decisions, naming the principle in the reason, so the implementation agent inherits it (for example, `State is a discriminated union (rejected: two booleans; model-the-domain)`). Do not cite a principle that changed nothing.
- Order Steps by `sequence-verifiable-units`: each step ends in a state its Check can verify.
- A principle never overrides a decision the user made in Step 3. When one argues against it, raise the conflict as a Step 3 question instead of changing the decision.

```markdown
## Implementation plan

### Approach

(The approach, why it was chosen, and the important scope boundaries)

### Decisions

- (Recorded as "X is A (rejected: B, because …)". Write branches that implementation reveals as "if X, do Y; otherwise do Z". For a split-off issue, state the dependency: "… is handled in #N (this issue does not wait for #N)" or "start after #N is done". Omit when there is none)

### Files

| Path | Symbol | Responsibility |
|---|---|---|
| `path/to/file.ts` | `symbolName` | (the outcome this place delivers) |

### Steps

1. **(outcome-sized heading)**
   - Target: `symbolName` in `path/to/file.ts`
   - Change: (the behavior, data contract, and boundary conditions to deliver)
   - Reference: `existingSymbol` in `path/to/existing-pattern.ts`
   - Check: (an observable check specific to this step; omit when there is none)

### Tests and verification

- [ ] (tests to add or update, and the behavior each verifies)
- [ ] `project-specific command`

### Risks

- (points that could be silently implemented wrong, compatibility, migration and rollback; omit when there are none)
```

In a Japanese plan, the step fields and the table columns are:

| English | Japanese |
|---|---|
| Target | 対象 |
| Change | 変更 |
| Reference | 参照 |
| Check | 確認 |
| Path | パス |
| Symbol | 対象 |
| Responsibility | 変更の責務 |
| Input | 入力 |
| Project state | 前提の状態 |
| Kind | 種類 |
| Result | 結果 |

For every step, state the exact file and symbol, intended outcome, non-obvious contract or edge case, and relevant existing pattern. State ordering when one step depends on another. Include new and changed tests with the behavior they prove, not only filenames. When the change adds or changes a text heuristic, also list its inputs as [Text heuristics](#text-heuristics) says.

Avoid full implementation code, routine import instructions, or details that compiler, lint, and tests make self-correcting. Include details whose omission could produce a plausible but wrong implementation, an expensive dead end, or an undetected scope violation.

Then check each step in the opposite direction. If the implementation agent could not reasonably read the step in more than one way, or if writing the step took nearly as much effort as implementing it, cut it back to the outcome and the contract.

Prefer 3–8 outcome-oriented steps. If a coherent plan needs substantially more, recommend splitting the issue before approval.

### Text heuristics

A text heuristic is code that decides something from text or names that people write freely, by a pattern, a keyword, a substring or a guess: a check of the commands a document mentions, of the `@path` imports in its prose, or of the key names in a settings file that look like secrets. Code that only parses text in a defined format, such as a JSON file or a version number, is not one, and neither is a judgment a model makes.

When the change adds or changes one, state its rule in the step: what text it reads, what it matches and what it leaves out, precisely enough to tell the result of any input. Do not cut the rule or its table back as over-specified. Under Tests and verification, put one table of inputs for each thing the code decides, covering the whole way from the raw text to the final result, and a list item that says each row is a test:

```markdown
| Input | Project state | Kind | Result |
|---|---|---|---|
| ``Use `pnpm`, never `npm`.`` | `pnpm-lock.yaml` exists | prohibition | no finding |
```

- **Input**: in the form the real text has, markup included, so that it reaches the decision. A check that reads only code spans never sees `npm` without the backticks above, and the test would pass whatever the check does. For a fenced block, name the block and give its line, as in ``in a `sh` block: npm install``, and write `|` as `\|`, saying in the list item that it stands for `|`. The plan is published in the issue, so replace every secret, personal name and local path with a made-up one.
- **Project state**: the state in which the rule is most likely to be wrong, or `—` when the result depends on none. For a check of `@path` imports, `@types/node` tests nothing unless a `types/` directory exists. For an ordinary input, it is the state in which the rule must act on that input.
- **Kind**: what the row tests. Its test must fail when the rule gets that wrong, whatever else the input contains, unless Decisions records the result as a known limit. "never `npm run <script>`" does not test a prohibition: a rule that skips placeholders passes it and still reports "never `npm`". A row may test several kinds, labelled with all of them, only when its test fails for a mistake in any one of them. The table needs an ordinary input of its own, labelled as ordinary in the plan's language, for each keyword or pattern that makes the rule act (report, extract or change), not only read; each alternative of a regular expression and each entry of a list written in the rule counts as one. Each table also needs, once and not for each keyword, one input of each kind below that can occur in the text it is about. The examples only show the kinds; take the wording of the inputs from the text this rule will read.
  - placeholder: `npm run <script>`
  - prohibition or negation: "never `npm`"
  - a name that contains the keyword, or fits the pattern, and means something else: `TOKEN_FILE` for `TOKEN`
  - the same token with another meaning: `@types/node`, a package and not an import
  - valid for a reason the rule does not look at: `npm start` without a `start` script, in a project with a `server.js`
  - another spelling of what the rule must act on: `X-API-Key` for `API_KEY`
- **Result**: what is right, also when that means the rule acts on it: a real key in a sentence that starts with "never" is still leaked. When the rule the plan describes does not give that result, change the rule. Ask the user (Step 3) when what is right is a product decision, or when getting it right would cost more than it is worth; record an accepted wrong result in Decisions as a known limit, and put the accepted result in the row.

At least one ordinary input always has a row. Under each table, name each keyword or pattern left without an ordinary input and each kind left without a row, with the reason it cannot occur or, for a change to an existing heuristic, the reason the change cannot alter its result.

## 4.5. Issue Body Consistency Gate

Implementation, pull request, and merge-gate agents read the whole issue body, including Completion criteria and Out of scope, not only the plan block. A body that still states an overturned premise sends them conflicting instructions. Before review, read the body as it will stand after the update — every section outside the markers plus the draft plan — and find:

- statements in Summary, Changes, Out of scope, Completion criteria, Verification, or other sections that conflict with Approach, Decisions, or Files;
- sections outside the plan block that conflict with each other;
- premises the investigation proved false;
- scope moved to an issue filed in Step 3.1 that Changes or Completion criteria still claims. Remove it, and state in Out of scope that it is handled in `#N` (add the section if absent).

Start from the notes taken in Step 3, but check the whole body; do not limit the check to those notes.

Revise each conflicting statement in place to the current decision, with the smallest edit that removes the conflict. Keep the section structure and the wording of unaffected sentences. Do not add a change log, strikethrough, or "previously…" notes; GitHub keeps the edit history, and leaving the old statement in the body invites readers to follow it. Rewrite Background only where it states something false, not to retell history. Do not move plan content into the body or duplicate it there; the body states what must be achieved, and the plan states how.

Write the revised body without the plan block to `<revised-body.md>` (start from a copy of `<original-body.md>`, edit it, and keep the existing plan block, if any, untouched; Step 7 replaces it). Record each revision as section, before, after, and the decision or evidence that required it.

If the title contradicts a decision, report it in Step 6; do not change the title.

The gate passes only when no conflict remains. Re-run it on the affected sections whenever the plan changes in Step 5 or Step 6.

## 5. Review With the Implementation-tier Model

Before showing the draft to the user, spawn one read-only reviewer subagent with the Agent tool:

- `subagent_type`: `general-purpose` (do not use `fork`; the reviewer must start without this conversation's context)
- `model`: `sonnet`
- task: simulate implementing only from the issue and plan, inspect the repository to verify claims, identify every point where it would need to guess, and flag steps that dictate mechanics it could derive by reading the target file once

Provide the reviewer the repository root, issue number or URL, issue title, the revised issue body from Step 4.5 (not the original), complete plan draft, and key evidence paths. Tell it to report any remaining conflict between the issue body and the plan as a blocker. If Step 3.1 filed issues, also provide their numbers and bodies, and tell it to report as a blocker any scope that falls between this plan and a new issue or is claimed by both. Tell it not to edit files or mutate GitHub and not to propose unrelated redesigns.
Paste the issue body, the plan and any new issue bodies into the prompt itself; do not pass a file path for them. The subagent may not be allowed to read files in your scratchpad, and a body it cannot read leaves it to guess.

When the change adds or changes code that reads text or names people write, paste the [Text heuristics](#text-heuristics) section into the prompt too, as the standard the plan has to meet, not as work for the reviewer. Do the same in the re-review when a revision is the first to add such code. Tell the reviewer to report as a blocker:

- a text heuristic the change adds or changes that has no table, or whose rule the plan does not state precisely enough to tell the results;
- a table without an ordinary input;
- a keyword or pattern that makes the rule act without an ordinary input of its own, or a kind without a row in one of the tables, even when another table has one, when the plan gives no reason, one that section does not accept, or one the repository contradicts;
- a row that would pass even if the rule got wrong what the row tests, or any one of the kinds it is labelled with, because its input does not reach the decision, or its project state or something else in the input hides the mistake, unless Decisions records its result as a known limit;
- a result that is not what is right, unless Decisions records it as a known limit;
- a result that the rule the plan states does not give.

Tell it not to report the table or the rule as over-specified.

Require this response shape:

```markdown
## Blockers
- [location] ambiguity or false assumption — evidence — decision/detail required

## Minor findings
- [location] likely silent divergence — evidence — suggested clarification

## Over-specified
- [location] mechanics derivable from the code — suggested reduction

## Verdict
READY | NOT READY
```

Resolve every blocker. Correct factual errors directly; ask the user about product or architecture decisions. Apply minor findings only when they prevent silent divergence or scope drift. Trim over-specified steps unless the detail prevents silent divergence.

After material revisions, ask the same reviewer for one focused re-review containing the prior findings, responses to them, and revised full plan. The re-review checks resolved blockers and regression around edited sections rather than reopening the entire design. Stop after one re-review; if blockers remain, return them to the user instead of looping.

The review gate passes only with no unresolved blockers.

## 6. Present for Human Approval

Show:

- repository and issue URL
- complete plan draft
- issue body revisions from Step 4.5 as `diff -u <original-body.md> <revised-body.md>`, with the decision or evidence behind each change, or a statement that none were needed
- a title that contradicts a decision, if any (reported only)
- issues filed in Step 3.1, with URLs and the scope each took over
- whether Step 3.5 ran, and how each red-team finding was handled
- the principles from `/flow:principles` that changed a decision, or a statement that none did
- reviewer verdict
- findings incorporated, and any findings rejected with evidence

Tool output is not shown to the user: put the plan and the diff in your reply itself.

Ask for one explicit approval covering both the plan and the body revisions in the latest complete draft. Any requested change invalidates prior approval. Re-review only when the revision changes behavior, architecture, scope, data contracts, or verification; then show the entire revised plan again.

## 7. Update the Issue Body

After approval, fetch the latest issue body again and save it byte-for-byte, the same way as in Step 1:

```bash
curl -sS --fail-with-body -H "Authorization: Bearer $(gh auth token)" \
  -o <latest.json> https://api.github.com/repos/<owner>/<repo>/issues/<number>
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py extract <latest.json> <latest-body.md>
```

Compare it with `<original-body.md>` (`cmp`). If they differ, someone edited the issue during planning: redo Step 4.5 on the latest body, show the new diff, and ask for approval again. Never overwrite another person's edit.

If they match, use the approved `<revised-body.md>` as the base (or `<latest-body.md>` when no revision was needed). Save the approved marker-free plan to a file as well, then run:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/merge_issue_plan.py --body-file <revised-body.md> --plan-file <approved-plan.md> --output <updated-body.md>
```

Before editing, run `diff -u <latest-body.md> <updated-body.md>` and confirm it contains only the approved revisions and the plan block. Update with `gh issue edit <number> --repo <owner>/<repo> --body-file <updated-body.md>`. Never embed multiline Markdown directly in a shell argument and never assemble the final body by hand. Do not alter the issue title, labels, milestone, assignees, or projects unless separately requested and approved.

The merge script appends the block when absent and replaces exactly one existing block. It rejects malformed, duplicate, or nested markers. If it fails, report the problem and stop rather than repairing the issue body without approval.

After editing, fetch the body again the same way and verify with `cmp` that it matches `<updated-body.md>`: the managed block equals the approved plan and the revisions outside it equal the approved diff. Report the issue URL. Do not begin implementation.
