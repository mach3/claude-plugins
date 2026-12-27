---
name: gate
description: Judge whether an open GitHub pull request is ready to merge, read-only; check its GitHub state (conflicts, checks, reviews when the repository requires them, unresolved threads), check the pushed code against the linked issue's completion criteria, recorded decisions, and scope with a fresh-context subagent, and report READY, FIX FIRST, or BLOCKED with the next action for each must and want item. Use when the user says "/flow:gate", "can this PR be merged", or asks for a final pre-merge check, for example after /flow:review or /flow:revise; do not use to fix code, reply to or resolve threads, edit bodies, push, or merge.
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/branch_sync.py:*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/branch_ids.py:*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py:*)
---

# Gate

Decide whether a pull request can be merged, and say exactly what stands in the way. This skill
only judges. Fixes belong to `/flow:revise` or the user; merging belongs to the user.

Run each `python3` script command in this skill exactly as written, as a Bash call of its own, with no
variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a
permission prompt.

## Boundaries

- Read-only. Never merge, approve, comment, react, resolve threads, edit the pull request or issue,
  change labels or reviewers, commit, stage, push, or modify the working tree.
- Judge the pushed head of the pull request, not local work. Uncommitted or unpushed changes are
  reported, never counted as part of the pull request.
- Do not depend on `/flow:revise` having run. Every check reads the current state of the pull request.

## 1. Resolve the pull request

Determine the repository with a read-only command such as `gh repo view --json nameWithOwner`. Never
guess between plausible repositories. Take the pull request from the argument (number or URL), or
from the current branch. Fetch:

```bash
gh pr view <number> --json number,url,state,isDraft,headRefName,headRefOid,baseRefName,mergeable,mergeStateStatus,reviewDecision,reviews,commits,body,closingIssuesReferences
```

Stop when the pull request is not open.

If `mergeable` or `mergeStateStatus` is `UNKNOWN`, GitHub is still computing it: query once more.
If it stays `UNKNOWN`, record it as unverified.

Read the branch's issue first: `linked_issue` from
`python3 ${CLAUDE_PLUGIN_ROOT}/scripts/branch_ids.py <headRefName>`, set only for
`<type>/<number>-…`. Then find the linked issues:

- **Closing issues** are the items of `closingIssuesReferences`: GitHub closes them on merge,
  whatever keyword the body uses (`Closes`, `Fixes`, `Resolves`, …) or when they are linked in the
  sidebar. Each one is closing even when the body calls it `Refs #N`. Read each from its own
  repository (`repository.owner.login`, `repository.name`).
- **Referenced issues** are the `#N` in the body after `Refs` or after a closing keyword (`close`,
  `fix` or `resolve` in any form, such as `Closes` or `Fixed`) that are not closing issues: GitHub
  does not close an issue it does not list, for example when the base is not the default branch,
  but its criteria still matter. Read them from the pull request's repository; `owner/repo#N` is
  not read.

Read each issue's body through files in the session's scratchpad, named by owner, repository and
number, since two repositories can have the same issue number. When `extract` exits 3, the number
is a pull request, not an issue: drop it and record a nit. When `curl` or `extract` fails
otherwise (for example no access to another repository, or a number that does not exist), drop
the issue and record it as unverified, whether it is closing or referenced, since a referenced
issue's decisions and Out of scope can block too:

```bash
curl -sSL --fail-with-body -H "Authorization: Bearer $(gh auth token)" \
  -o <issue.json> https://api.github.com/repos/<issue-owner>/<issue-repo>/issues/<issue-number>
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py extract --issue <issue.json> <issue-body.md>
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py read <issue-body.md>
```

When `closingIssuesReferences` and the body name no issue at all and `linked_issue` is set, read it
the same way, as a referenced issue: it is the linked issue. When they name issues that were all
dropped, there is no linked issue; do not read `linked_issue` in their place. When `linked_issue` is
set and is not among the issues `closingIssuesReferences` and the body name, record it as a nit.

From each linked issue, use its Completion criteria, Out of scope, and the managed `<!-- implementation-plan:start -->`
block with its Decisions (under English or Japanese headings: 完了条件, 対象外, 確定した判断). When
`completion_criteria` is null, find the criteria by reading the body, and say so. When there is no linked issue,
layer 2 checks only the body against the diff.

Local state: when the current branch is the pull request's head branch, run
`python3 ${CLAUDE_PLUGIN_ROOT}/scripts/branch_sync.py` and compare its `head` with `headRefOid`.
Record unpushed commits (`relation` is `ahead` or `diverged`) and uncommitted changes (`dirty`). When the current branch is another
branch, skip the local comparison and say so.

## 2. Layer 1: GitHub state

These checks are mechanical. Apply them exactly.

- **Draft** — `isDraft: true` is a must item.
- **Conflicts** — `mergeStateStatus: DIRTY` (or `mergeable: CONFLICTING`) is a must item.
- **Behind base** — `mergeStateStatus: BEHIND` is a must item: the base requires the branch to be up
  to date.
- **Checks** — run `gh pr checks <number> --required --json name,state,bucket,workflow` and
  `gh pr checks <number> --json name,state,bucket,workflow`, as two separate Bash calls with no
  operator after them. Judge from the JSON they print, not from the exit status, which is non-zero
  for failing and pending checks too. A call that prints no JSON and says `no required checks
  reported` means no check is required; one that says `no checks reported` (either call) means the
  pull request has no checks, and there is nothing to report. Any other output without JSON (an
  authentication, network or API error) leaves the checks unverified. A required check in bucket
  `fail` or `cancel` is a must item; `pending` is a must item until it finishes; `pass` and
  `skipping` do not block. A check in the second list that is not in the first (same `name` and
  `workflow`) is a want item when its bucket is `fail` or `cancel`, and is not reported otherwise.
  `gh pr checks` keeps only the newest run of each check, so a re-run that passed replaces the run
  that failed; never judge checks from `statusCheckRollup`.
- **Reviews** — only when `reviewDecision` is set. An empty or null decision (`gh pr view` prints
  `""`) means the repository does not require reviews (common for solo projects): skip this check
  and say so in the report.
  Otherwise, `CHANGES_REQUESTED` or `REVIEW_REQUIRED` is a must item. With `APPROVED`, compare the
  commit of the latest approving review (`reviews[].commit.oid`) with `headRefOid`; a difference
  means commits were pushed after approval, which is a must item until re-reviewed.
- **Threads** — fetch review threads with
  `gh api graphql --paginate -f owner=<owner> -f repo=<repo> -F number=<number> -F query=@${CLAUDE_PLUGIN_ROOT}/queries/review_threads.graphql`
  and count those with `isResolved: false`, marking outdated ones. When reviews are
  required, any unresolved thread is a must item; otherwise list them as want items. List them by
  link and gist only; judging their content is `/flow:revise`'s job.
- **Other** — `mergeStateStatus: BLOCKED` with no must item above to explain it is a must item from
  a rule this skill cannot see (for example a ruleset); report it as such.

## 3. Layer 2: the code against the issue

Run this layer with one read-only subagent that has none of this conversation's context, so the
session that wrote the code does not grade itself:

- `subagent_type`: `general-purpose` (not `fork`)
- input: repository root, pull request number and URL, base branch, `headRefOid`, the full pull
  request body, the items of `closingIssuesReferences` as a list of `owner/repo#N` (it includes
  closing issues that could not be read), and the full body of every linked issue, each labelled
  `owner/repo#N` and closing or not. Paste the bodies into the prompt itself; do not pass a
  file path for them. The subagent may not be allowed to read files in your scratchpad, and then
  this session ends up checking its own work
- instructions: do not edit files or touch GitHub; read the code at `headRefOid` (`git diff
  origin/<base>...<headRefOid>`, `git show <headRefOid>:<path>`); return facts with evidence, not a verdict;
  with several linked issues, a change is outside the plan only when no linked issue's plan or
  Changes covers it, and one issue's Out of scope does not override another linked issue's plan
  that covers the change; for each `not verifiable statically` criterion of a closing issue, look
  for its record in the body as [Recorded checks](#recorded-checks) defines it, pasting that
  section into the prompt, and report a checked box that matches no criterion as the unusable
  record of the criterion it most likely meant

When `headRefOid` is not available locally, do not fetch; ask the user to fetch, or record layer 2
as unverified.

Require this response shape:

```markdown
## Completion criteria
- [owner/repo#N criterion] met | not met | not verifiable statically — evidence (file:line, test name, or why)
  - (closing issue, not verifiable statically only) record: its first line, `Run by` and `Commit` | none | unusable — the reason

## Recorded decisions
- [decision] followed | violated — evidence

## Scope
- [path or change] outside the plan or listed in Out of scope (対象外) — evidence; mentioned in the PR body: yes | no

## Pull request body
- [statement] accurate | inaccurate — evidence
```

The body check covers the closing keywords and `Refs #N` against `closingIssuesReferences` (a
closing issue the body calls `Refs #N`, or a `Closes #N` that GitHub does not list, is inaccurate),
`Breaking Changes`, `Verification`, `Review Points`, and `Open Items`. In the last two, check only
what an item claims about the code: a judgment such as "this order is fragile" or an open question is
neither accurate nor inaccurate. Records of live checks, and bullets that say how a
case only a live run or reading can check was checked, are not part of the body check: what a live
check observed cannot be seen in the code, so neither is ever `inaccurate`.

Verify every `not met`, `violated`, out-of-scope, and `inaccurate` item yourself against the cited
evidence before using it. Drop items whose evidence does not hold. Find each record the subagent
reports in the body yourself, and judge it by [Recorded checks](#recorded-checks).

## Recorded checks

A record says that a completion criterion was verified by a live run, which code cannot show. Only
records count; any other wording in the body does not. `/flow:pr` writes one for a check made before
the pull request is opened, and `/flow:revise` for a check made after; they follow this section.

```markdown
- [x] <criterion text>
  - Run by: <who ran it: the user, or the agent and how it started the session>
  - Commit: <SHA the check ran on, at least 7 characters>
  - Checked: <what was run, and what was observed>
  - Carried: <later SHA, at least 7 characters> — <why the commits after `Commit` do not affect the check>
```

`Run by`, `Commit` and `Checked` are required; `Carried` is present only on a carried record.

- **Where**: in the body's verification section, the one headed `Verification`, `検証方法` or `検証`,
  or, in a body filled from the repository's pull request template, the template's section for
  verification.
- **Criterion text**: the criterion as the issue body states it, Markdown included, without the
  issue's own checkbox, with its line breaks joined into single spaces. Quote it in the issue's
  language, even when the pull request is in another one. With more than one closing issue, prefix
  it with `owner/repo#N: `, naming the issue it belongs to. A quote matches a criterion when, any
  such prefix removed, the two are equal after trimming and collapsing each run of whitespace to one
  space. Take it from the body itself: `completion_criteria` from `issue_body.py read` holds only
  an item's first line.
- **Run by**: a check the agent ran, such as in a child session, counts; say so here.
- **Commit**: as the user or the conversation states it; when neither does, ask, and never guess.
  It stays the commit the check ran on, even when the record is carried.
- **Carried**: only on a record the user carries to a later commit, judging that the commits after
  `Commit` do not affect the check; the reason is the user's, and this skill does not judge it.
  Carrying it again replaces the line, with a reason that covers every commit after `Commit`.
- **Checked**: names both what was run and what was observed. `OK`, `verified` or `checked by hand`
  alone is not a record.
- **Not verified**: a criterion with no live check is a plain bullet, not an unchecked box, so
  ticking it in GitHub's interface cannot make a record without the three sub-items.
- **One per criterion**: a new record replaces the criterion's earlier record or its not-verified
  bullet.
- Tests and static checks are not live checks and are not written as records.

A record is **unusable** when it breaks a rule of this section, such as a quote that matches no
criterion, a missing `Run by`, `Commit` or `Checked`, a bare `Checked`, or a `Carried` line
without a reason. Its **effective commit** is the SHA in `Carried` when the record has one, and
`Commit` otherwise. A usable record is **current** when `headRefOid` starts with its effective
commit, compared without regard to case, and, for a carried record, some `oid` in the pull
request's `commits` starts with its `Commit`, since the reason covers only commits after that one.
Otherwise it is **stale**. Only a current record counts, and only for a closing issue's `not verifiable statically` criterion;
anywhere else a record changes nothing.

## Review Points and Open Items

Two sections of the pull request body tell the reviewer what is left to them. `/flow:pr` writes them
and `/flow:revise` updates them; they follow this section.

- **Review Points** (`レビューポイント`): the places the reviewer should look at closely, each with
  the reason. A fix that `/flow:polish` reports no review has seen is one: name the file and what it
  changed, and give that as the reason. Being listed here does not affect the verdict; a false claim
  about the code still is an inaccurate body statement.
- **Open Items** (`未解決の項目`): what still needs a decision. Each item is an **open item**, which is a
  want item. It holds:
  - open questions;
  - review findings that were not applied and still need a decision, not those the code refuted or a
    decision settled;
  - tests flagged for the user to decide, such as candidate removals;
  - critical test gaps left, and behaviors a `/flow:polish` fix added without a test;
  - skipped checks, with their residual risk. A completion criterion with no live check is not one of
    them: it stays in the verification section only. Neither is a case that `/flow:test-essentials`
    left out because only a live run or reading can check it: a plain bullet in the verification
    section says how it was checked or that it was not, unless a criterion's entry there already does;
  - limits the agent accepted that neither the user, the issue nor its plan decided;
  - a **pending decision**: one the user has made that needs a change to the code, the tests or an
    issue body not made yet. Its text records the decision and that the change is pending.

Anything else the user, the issue or its plan has decided, scope exclusions included, goes in neither
section; it belongs in `Design Decisions`. A skill that writes an item and cannot tell whether it belongs in
Review Points or Open Items puts it in Open Items.

- **Headings**: a new heading is written in one of the two spellings above, whatever language the rest
  of the body is in. When reading, ignore case and heading level. An existing heading that means the
  same as Review Points, such as `レビュー観点`, is the Review Points section wherever a skill names
  it, and keeps its name: older bodies and repository templates have no fixed spelling. Only the
  two spellings make an Open Items section.
- **Items**: each top-level list item is one item, ticked or not, and so is each paragraph outside a
  list. A line that only says there is nothing (`None.`, `なし`), with or without a bullet, and an
  HTML comment are not items.
- **A body without an Open Items section** was written before the two sections were split, or by hand,
  and its Review Points may hold unresolved items: each Review Points item is an open item, and so a
  want item. Go by whether the section is there, not by what the items say.
- **Writing**: a skill that fills the repository's template, items or not, or that changes either
  section of a body that already exists, adds a missing one only when an item goes into it, except that
  a body with a Review Points section always gets an Open Items section: without it, the body would be
  read by the rule above. A section with no item holds `- None.`. A skill that edits only other parts
  of an existing body leaves both sections as they are and adds neither, so unresolved items under Review
  Points keep counting.

## 4. Layer 3: local checks

Run the project's tests and static checks only when CI does not already run them for this pull
request, and only when local `HEAD` equals `headRefOid` with a clean working tree. Otherwise skip and
state why. A failure is a must item.

## 5. Verdict

Sort every finding into one level and assign the verdict with these definitions and criteria. Do
not reinterpret them per run. Each level is defined by what the user does about it:

- **must** — merging would be wrong or is impossible. Do not merge until it is fixed.
- **want** — merging is possible, but there is a cheap fix or a check a person must make. Every
  want item carries a next action. By default the user handles all of them; skipping one is the
  user's explicit choice.
- **nits** — only to be known. No action.

**must** items:

- a layer 1 must item;
- a completion criterion of a closing issue is `not met` (merging would close an unfinished
  issue);
- a recorded decision is `violated`;
- an out-of-scope change is not mentioned in the body;
- a layer 3 check fails;
- an item needed for the verdict is unverified (`UNKNOWN` merge state, checks, a closing or
  referenced issue that could not be read, layer 2 not run).

**want** items:

- an inaccurate body statement, including the closing keywords and `Refs #N`;
- unpushed commits on the local branch;
- uncommitted changes on the local branch;
- unresolved threads in a repository that does not require reviews;
- a completion criterion of a closing issue is `not verifiable statically` and has no current
  record. One with a current record is no item;
- failing non-required checks;
- each open item of the body (see [Review Points and Open Items](#review-points-and-open-items)). List
  it once, even when what it says is also inaccurate, and note the inaccuracy there.

**nits**:

- out-of-scope changes the body mentions;
- a completion criterion `not met` or `not verifiable statically` for an issue that is not closing;
- a linked-issue nit from step 1: a branch name that names an issue other than the ones
  `closingIssuesReferences` and the body name, or a number that is a pull request.

The verdict:

- **BLOCKED** when there is any must item;
- **FIX FIRST** when there is no must item and any want item. The user may merge once every want
  item is handled or explicitly skipped. When handling one changes the pull request (a push or a
  body edit), run `/flow:gate` again before merging. A live check clears its want item only once it
  is recorded in the body (see [Recorded checks](#recorded-checks)); any other check a person made
  leaves nothing this skill can see, so a rerun still lists it, and the user, not this skill,
  decides that it is handled;
- **READY** otherwise, with nits at most.

## 6. Report

Lead with the verdict. Then list each must item with its evidence and the next action:

- code or tests need fixing, or review threads need triage → `/flow:revise`;
- an out-of-scope change the body does not mention → `/flow:revise` to remove it, or mention it in
  the body (`/flow:revise` step 5 or a manual edit);
- conflicts or behind base → the user rebases or merges the base;
- commits after approval, or review missing → the user requests a review;
- checks pending → wait and run `/flow:gate` again.

Then list each want item with its evidence and the next action:

- the body is inaccurate → `/flow:revise` (step 5) or a manual edit;
- unpushed commits → the user pushes;
- uncommitted changes → the user commits and pushes them if they belong to this pull request, or
  confirms that they do not;
- unresolved threads in a repository that does not require reviews → `/flow:revise` to triage;
- a closing issue's criterion `not verifiable statically` → verify it with a live run, then record it
  with `/flow:revise`. When its record is unusable, give the reason, so the record is fixed instead
  of the check repeated. When the record is stale and no `oid` in the pull request's `commits`
  starts with its `Commit`, compared without regard to case, the history was rewritten: say to
  re-run the check. Otherwise list the `commits` after its `Commit`, marking those after its
  `Carried` SHA as new, and say to re-run the check, or to carry the record with `/flow:revise`
  when the user judges that none of the listed commits affects it;
- failing non-required checks → check whether the pull request causes the failure;
- a pending decision → `/flow:revise` makes the change;
- any other open item → the reviewer decides it, and `/flow:revise` moves a decided one to
  `Design Decisions`. The reviewer can also call it only a place to look at, or wrong or out of date:
  `/flow:revise` then puts it in `Review Points`, adding Open Items when the body has none so that it
  stops counting, or corrects or removes it.

Then, when the body has an Open Items section, list its `Review Points` items under their own heading,
as places to look at closely, saying that being listed does not affect the verdict. Leave the list out when there
is none.

Then list the criteria verified by a current record, each with who ran it and the commit, and
for a carried record also the commit it was carried to and the reason.

Then list the nits with their evidence, the checks skipped with their reason (reviews not required,
layer 3 covered by CI, local branch differs), and confirm that nothing was changed.
