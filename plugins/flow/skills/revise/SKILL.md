---
name: revise
description: Collect the review feedback on the current branch's open GitHub pull request, and the findings of a /flow:review report in the same conversation, verify each one against the code, triage it with the user, implement the accepted fixes in the working tree, and update the pull request and linked issue bodies when the fixes change what they state, when the user reports a live check of a completion criterion, or when an Open Items item is decided, only after explicit approval of the exact text, and post the record of that review as one pull request comment under the same approval. Use when the user says "/flow:revise", "handle the review comments", "triage the PR feedback", "fix the review comments" or "fix what the review found"; do not use to reply to or resolve review threads, commit, push, or create a pull request.
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/stage.py:*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/branch_ids.py:*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py:*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/merge_issue_plan.py:*)
---

# Revise

Turn review feedback on an open pull request into verified, triaged fixes. The core of this skill is judging each comment, and each finding of a `/flow:review` run in this conversation, against the code before acting on it. Replies to reviewers belong to the user; this skill prepares the facts they need to write them.

Run each `python3` script command in this skill exactly as written, as a Bash call of its own, with no
variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a
permission prompt.

## Boundaries

- Never reply to, react to, resolve, or submit a review on any thread or comment. Leave all reviewer communication to the user. The one comment this skill posts is the record of a `/flow:review` run (step 5), after the user approves its full text.
- Never commit, stage, push, rebase, or otherwise modify the branch history. Leave the fixes uncommitted in the working tree.
- Never edit a pull request or issue body without showing the exact final text and receiving explicit approval of it. Do not change titles, labels, reviewers, assignees, milestones, or projects.
- Record a live check only as the user or the conversation reports it. Never write a record for a check that did not run.
- Do not treat a review comment as correct because a reviewer or bot wrote it. Every accepted fix must be backed by repository evidence.
- Keep fixes within the triage the user approved. Report useful but out-of-scope work instead of absorbing it.

## 1. Resolve the pull request and baseline

Determine the repository and its default branch with a read-only command such as `gh repo view --json nameWithOwner,defaultBranchRef`. Never guess between plausible repositories. Identify the open pull request for the current branch with `gh pr view --json number,url,state,author,headRefName,baseRefName,body`; if none is open, stop and report.

Then check that the steps before this one are done, so the local branch matches the reviewed code:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/stage.py --repo <owner/repo> --default-branch <default> --for revise
```

When the script fails, stop and report its message.

Each entry of `missing` is a step to do first. Tell the user the step: a `manual` action in words (with `facts.error` for `check_remote`).

- An entry with `skippable` false stops the skill, even when the user said to proceed.
- A `push` entry with `skippable` true means unpushed commits that reviewers have not seen. Stop and say so, unless the user has explicitly said to proceed, in the arguments, earlier in the conversation, or in reply to this stop. Then continue, and name the skipped step in the report.

Read applicable `CLAUDE.md` files. Record the starting `HEAD`. Inspect status, staged changes, unstaged changes, and untracked files, and record which paths and hunks predate this task. All pre-existing changes are user-owned; preserve them and stop for clarification if safe ownership cannot be determined.

If `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/branch_ids.py` prints a `linked_issue` (the branch is `<type>/<number>-…`), read that issue's body through a file in the session's scratchpad:

```bash
curl -sS --fail-with-body -H "Authorization: Bearer $(gh auth token)" \
  -o <issue.json> https://api.github.com/repos/<owner>/<repo>/issues/<issue-number>
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py extract <issue.json> <issue-body.md>
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py read <issue-body.md>
```

Its Completion criteria, Out of scope, and managed `<!-- implementation-plan:start -->` block (under English or Japanese headings: 完了条件, 対象外) define the intended scope for triage. When `completion_criteria` is null, find the criteria by reading the body, and say so.

## 2. Collect the feedback

Fetch review threads with GraphQL, because only GraphQL exposes whether a thread is resolved:

```bash
gh api graphql --paginate -f owner=<owner> -f repo=<repo> -F number=<number> \
  -F query=@${CLAUDE_PLUGIN_ROOT}/queries/review_threads.graphql
```

Also fetch review summaries and conversation comments with `gh pr view <number> --json reviews,comments`.

Skip resolved threads. Keep outdated threads but mark them, since the code they refer to has moved. Keep threads whose last comment is by the pull request author as well: an author reply does not mean the matter is settled. A comment by the pull request author that starts with `<!-- flow:review ` is the record of an earlier review, not feedback: skip it.

Also collect the findings to handle, as the `## Review record` section of `${CLAUDE_PLUGIN_ROOT}/skills/review/SKILL.md` defines them, of every `/flow:review` report in this conversation whose pull request is the one step 1 resolved and that is not handled yet, as that section defines it. A finding two reports share is one finding. When none of these reports has one, collect nothing: `/flow:review` records such a review itself. The reports whose findings are collected are the **collected reports** below. They get one record, whose reviewed commit is that of the newest `/flow:review` report on the pull request.

Also collect, from the pull request body step 1 fetched, its open items, as the `## Review Points and Open Items` section of `${CLAUDE_PLUGIN_ROOT}/skills/gate/SKILL.md` defines them (in a body without an Open Items section, they are under `Review Points`), and any other item of the two sections the user names, and, from the arguments and the conversation, the live checks the user reports of completion criteria, or of a case the body's verification section lists in a plain bullet: what was run, what was observed, who ran it, and the commit it ran on, and the records the user says still hold at a later commit, with the user's reason. When there is any live check or record to carry, take the closing issues from `gh pr view <number> --json closingIssuesReferences`, and read each one step 1 did not read from its own repository (`repository.owner.login`, `repository.name`), the same way with `extract --issue`; a record quotes the criterion of a closing issue.

## 3. Verify and triage

Check every remaining comment and every finding of the collected reports against the code at `HEAD`, the issue, and the plan. Apply the same standard to human reviewers, bots and `/flow:review`. Classify each one; "comment" below covers a finding too:

- **Fix** — the comment identifies a real defect or a warranted change within the pull request's scope. State the planned change.
- **Body edit** — the comment is right, and only the pull request or issue body needs to change. State the planned edit; step 5 drafts it. When it is the body of an issue step 1 did not read, read that issue first from its own repository, the same way with `extract --issue`; when it cannot be read, the finding is Open, with the reason.
- **Decline** — the comment rests on a false premise or conflicts with a recorded decision. State the evidence.
- **Out of scope** — the point is valid but belongs outside this pull request. Suggest it as a separate issue.
- **Answer only** — the comment is a question that needs no code change. Summarize the answer the facts support. When a `question` finding needs an answer only the user has, ask for it in the table.

A finding needs no **Fix** and no **Body edit** when a commit after the one its report reviewed, an uncommitted change in the working tree or an edit of the body made since that review already fixed it: show it as already fixed, and by what.

Read each thread in full, including the author's replies, and let them inform the classification. A promise such as "will fix" still needs the fix. A claim such as "fixed in abc123" must be checked against the code; if the code does not bear it out, classify the thread as a fix. A reasoned refusal counts as a decline only if the evidence supports it. A reply that asks the reviewer a question leaves the thread **awaiting reviewer**: it needs no action now, but list it.

When a comment requires a product or architecture decision that the issue and plan do not settle, do not classify it yourself. Put it to the user as a focused question.

Classify each collected `Open Items` or `Review Points` item as well:

- **Settled** — the user has decided it, in the arguments or the conversation, or its text records a pending decision. Step 5 moves it to `Design Decisions` with the decision. When the decision needs an edit of a body, it is also a **Body edit**. When it needs a change to the code or tests, such as removing a test, it is also a **Fix**: step 5 moves the item only once step 4 has made the change in the working tree, and an item whose change is left incomplete or blocked is treated as **Open** in step 5, as a pending decision, and is reported.
- **Look closely** — the user says it is only a place to look at, or it is under `Review Points` in a body that has an Open Items section and the user neither decides it nor says it still needs a decision. Step 5 puts it in `Review Points`, or leaves it there.
- **Open** — not decided yet. List it in the table and ask the user to decide it, call it only a place to look at, or leave it open; the reply to the table settles which. An item under `Review Points` that the user moves to `Open Items`, or says still needs a decision, is Open too.

Apart from its class, which still says where the item goes, an item is **stale** when it is wrong or out of date: the user reports it so, for example from a `/flow:gate` report, or says it is already resolved without a decision to record, or a fix made in step 4 or a **Body edit** leaves it wrong, out of date or resolved. What either leaves stale can be any item of the two sections, collected or not. List a stale item that leaves nothing to look at or decide as removed in the table, and do not ask the user to decide it. A Settled item is never stale: step 5 writes its decision in place of its text.

A finding of the collected reports that the user leaves undecided, or that is accepted but left incomplete or blocked by step 4, is a new item, Open: it has no thread to keep it in sight, and the record does not list it.

Every item from the report of step 4's `/flow:polish` run that belongs in one of the two sections is a new item: Look closely when it belongs in `Review Points`, such as a fix no review has seen, and Open when it belongs in `Open Items`, such as a finding that still needs a decision or an untested behavior. New items do not exist yet when the table is shown: the user first sees them in the body step 5 shows. Approving that body leaves them as they are, and an item the user decides there becomes Settled, so step 5 shows the body again. When a decision made in step 5, on a new item or any other, needs a change to the code or tests, the item becomes Open instead, whichever class it had, as a **pending decision** (gate's `## Review Points and Open Items` section), and step 6 reports it as a fix for the next `/flow:revise` run.

An item is a **section change** when it is new, when it is Settled, when it is stale, when it becomes a pending decision, or when its class puts it in a section other than the one it is in. Only the last of these reads differently in a body without an Open Items section, because everything under its `Review Points` counts as open until that section exists: there a Look closely item is always a section change, and an Open item that is not stale is not one by itself, but step 5 moves all of them when any other item is one. Judge it again after step 4, which can add new items, turn a Settled item Open or make another item stale, and once step 5 has drafted the **Body edits**, which can make one stale too.

Present the triage as a table with the comment link, location, reviewer, gist, classification, and reason or planned change. A finding of the collected reports shows `/flow:review` and its class in place of the link and the reviewer; one that matches a thread shares its row. The collected `Open Items` and `Review Points` items, the reported live checks and the records to carry to a later commit go in the same table. For each reported check, the table names the closing issue's criterion it records, or the case whose bullet it updates, and asks for whatever a record needs that neither the user nor the conversation states (who ran it, what was run and observed, the commit, and for a carried record the reason), so one reply settles the table. A check reported, or a record to carry, in the same run as a **Fix** is not written: the fix becomes a new head commit once pushed, so the check has to run again, or the record be carried, after the fix is pushed. Wait for explicit approval before editing any file. When the approved triage holds no **Fix** and nothing else step 5 says it runs for, skip steps 4 and 5 and report in step 6. Any requested change to the triage invalidates prior approval: revise it, show the whole table again, and ask again.

## 4. Implement the accepted fixes

Skip this step, `/flow:polish` included, when the triage holds no **Fix**.

Implement in the parent agent so concurrent workers cannot race on the shared working tree. For each fix, re-read the current target and the relevant existing pattern, make the smallest complete change that addresses the comment, and run the narrowest check that can expose mistakes. Never weaken tests merely to obtain a pass.

After all fixes, run the relevant formatter in path-scoped mode where possible, static checks, and focused tests. If a command is unavailable, unsafe, or too expensive, record the reason and residual risk.

Then invoke `/flow:polish` and follow it completely. Pass the starting `HEAD` from step 1 as the base, the review comments, the findings of the collected reports and the approved triage as the intent, and the pre-existing changes as excluded. This skill's invocation already covers the fixes `/flow:polish` applies. Keep the new items its report makes (step 3) for step 5.

## 5. Update the pull request and issue bodies

Decide whether the fixes or a **Body edit** make any statement in the pull request body, the linked issue or an issue a **Body edit** changes inaccurate, such as the summary, design decisions, breaking changes, verification, the plan's recorded decisions or steps, the completion criteria, or the scope exclusions. This step also runs for a **Body edit**, collected reports (even when every finding was declined, since their record may still be due), a live check to record, a record to carry to a later commit, a section change, and a case only a live run or reading can check, when the report of step 4's `/flow:polish` run lists it or the user reports its check. If none of these applies, say so and skip this step.

Otherwise, fetch the latest bodies that change byte-for-byte into the session's scratchpad; without a **Fix** or a **Body edit**, only the pull request body changes, and when only the review record is left to draft, no body does: fetch none. Do not use `gh` with a redirect or pipe: in sandboxed projects that runs inside the sandbox and fails TLS verification. Use `curl` and the script instead; stop and report when either fails:

```bash
curl -sS --fail-with-body -H "Authorization: Bearer $(gh auth token)" \
  -o <pr.json> https://api.github.com/repos/<owner>/<repo>/pulls/<number>
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py extract <pr.json> <pr-body.md>
curl -sS --fail-with-body -H "Authorization: Bearer $(gh auth token)" \
  -o <issue.json> https://api.github.com/repos/<issue-owner>/<issue-repo>/issues/<issue-number>
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py extract <issue.json> <issue-body.md>
```

Draft the revisions:

- Pull request body: change only the statements a **Body edit** names and those the fixes or a **Body edit** made inaccurate, keeping the existing structure. A record or not-verified bullet keeps quoting its criterion as the edited issue states it; a record whose check does not show what the new text asks becomes a not-verified bullet.
- A live check: write it as a record in the format of the `## Recorded checks` section of `${CLAUDE_PLUGIN_ROOT}/skills/gate/SKILL.md`, with what step 3 settled. A record the user says still holds at a later commit: add or replace its `Carried` line, and leave `Commit` as it is. Carry it only while some `oid` in `gh pr view <number> --json commits` starts with its `Commit`, and with a reason that covers every commit after `Commit`; when the history no longer holds `Commit`, say the check has to run again instead.
- A case only a live run or reading can check: write it in the verification section, as the `## Review Points and Open Items` section of `${CLAUDE_PLUGIN_ROOT}/skills/gate/SKILL.md` says, adding that section, headed as gate's `## Recorded checks` section says, when the body has none. When the body already lists the case, update its bullet instead of adding another. It is not a new item and not a section change.
- A section change: first remove each stale item that leaves nothing to look at or decide, and correct the text of the other stale ones. Then put every item where its class says: a **Settled** item in `Design Decisions` with the decision, adding that section when the body has none; a **Look closely** item in `Review Points`; an **Open** item in `Open Items`, a pending decision with the decision and that its change is pending in its text. Add a missing section, and fill one left empty, as the **Writing** rule of gate's `## Review Points and Open Items` section says.
- No section change: leave both sections as they are and add neither.
- Issue implementation-plan block: revise the marker-free plan and merge it with the script `/flow:plan` uses, never by hand:

  ```bash
  python3 ${CLAUDE_PLUGIN_ROOT}/scripts/merge_issue_plan.py --body-file <issue-body.md> --plan-file <revised-plan.md> --output <updated-issue-body.md>
  ```

- Issue text outside the block: edit only the affected sections and preserve every other byte.
- The review record, for collected reports: draft it as the `## Review record` section of `${CLAUDE_PLUGIN_ROOT}/skills/review/SKILL.md` says. Its bullets are the findings fixed in the working tree, the findings whose body change is in this step's drafts, and the findings already fixed. When its **own** or **new** condition does not hold, do not draft it, and say why.

For each body, show what changed and the complete final text; for the review record, show the complete text. Ask for one explicit approval of all of them, or of the record alone when no body changes. When the user approves the bodies but declines the record, go on without it. When the user declines a body change, take it out of that body, take out of every body the corrections only it called for, judge again the `Open Items` and `Review Points` items that depended on it, and take out of the record every finding that led to no other change. Show what changed and ask again. If the fixes are not yet pushed, say so, since the updated text will describe code reviewers cannot see yet. Any requested edit invalidates prior approval.

After approval, fetch each body again the same way and compare it with `cmp`. If it changed since drafting, redo the draft on the new body and ask again. Otherwise update the issue bodies first, with `gh issue edit <issue-number> --repo <issue-owner>/<issue-repo> --body-file <path>`, naming the repository each was read from, and the pull request body after them, with `gh pr edit <number> --body-file <path>`. After each update, fetch the body again and confirm with `cmp` that it matches the approved text.

Post the review record last, once every body update is confirmed, as the **Posting** part of its section says. When a body has to be drafted again, the record goes with it into the new approval. When an update fails, update and post nothing more: show the error and ask whether to try again or to go on without that body change. To go on, draft what is left again as if that change had not been approved, and ask for approval of it: the record names no change that was not made, and an edit of an issue body, whatever called for it, is an Open item of the pull request body whose text says that it is a pending decision: accepted, and still to be made. A change of the pull request body itself is only reported in step 6.

## 6. Report

Report concisely:

- a per-comment result table, the findings of the collected reports included: comment link (or `/flow:review` and the class), classification, what changed and in which files, or the reason for declining;
- threads awaiting a reviewer's response;
- validation commands and results, including skipped checks and residual risk;
- the `/flow:polish` report, with the fixes no review has seen, the untested behaviors, and every item it did not apply with its reason and whether it still needs a decision;
- pull request and issue body updates applied, or why none were needed, including the live checks recorded and the `Open Items` and `Review Points` items added, moved, corrected or removed;
- the URL of the review record, or why none was posted, when there were collected reports;
- each reported live check, and each record to carry, that was not written because this run made a fix, with the instruction to run the check again, or carry the record, with `/flow:revise` after the fix is pushed;
- any accepted fix or body change left incomplete, blocked or failed, and any decision made in step 5 that still needs a code change;
- the step skipped in step 1, when the user said to proceed with unpushed commits;
- confirmation that the changes remain uncommitted, or that the run changed no file, and that no reply or resolve was posted, nor any comment other than the review record;
- the next step, from the stage: run `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/stage.py --repo <owner/repo> --default-branch <default>`. When its `need` is not empty, fetch every entry in the same turn, each into its own file in the session's scratchpad, with `curl -sSL --fail-with-body -H "Authorization: Bearer $(gh auth token)" -o <file> "<url>"`, then run it again adding `<flag> <file>` for each entry. When `curl` or the script fails here, report the failure as the next step being unknown. Report the stage and its `next`, with these exceptions. At `uncommitted` → `/flow:commit`, add that pushing follows the commit, and then the step after the push. At `unpushed`, add the step after the push. At `pr_open`, such as after a run that only edited the bodies, name the step after the push instead of `next`.

  The **step after the push** is `/flow:gate` when this run had collected reports, their record posted or not. Otherwise it is the one **Next step from the record** gives in the `## Review record` section of `${CLAUDE_PLUGIN_ROOT}/skills/review/SKILL.md`. In every case, when a pending decision is left, name `/flow:revise` first.

Do not claim completion when an accepted fix or a verified in-scope defect remains unresolved. A `nit` that `/flow:polish` left unfixed under its conditions does not count as one.
