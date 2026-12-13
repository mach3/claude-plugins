---
name: gate
description: Judge whether an open GitHub pull request is ready to merge, read-only; check its GitHub state (conflicts, checks, reviews when the repository requires them, unresolved threads), check the pushed code against the linked issue's completion criteria, recorded decisions, and scope with a fresh-context subagent, and report READY, READY WITH NOTES, or BLOCKED with the next action for each blocker. Use when the user says "/flow:gate", "can this PR be merged", or asks for a final pre-merge check, for example after /flow:pr or /flow:revise; do not use to fix code, reply to or resolve threads, edit bodies, push, or merge.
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
gh pr view <number> --json number,url,state,isDraft,headRefName,headRefOid,baseRefName,mergeable,mergeStateStatus,reviewDecision,reviews,commits,body
```

Stop when the pull request is not open.

If `mergeable` or `mergeStateStatus` is `UNKNOWN`, GitHub is still computing it: query once more.
If it stays `UNKNOWN`, record it as unverified.

Find the linked issue from the branch name (`linked_issue` from
`python3 ${CLAUDE_PLUGIN_ROOT}/scripts/branch_ids.py <headRefName>`, set only for
`<type>/<number>-…`) and from `Closes #N` / `Refs #N` in the body. When they disagree, record it as a
note and use the one in the body. Read the issue body through a file in the session's scratchpad:

```bash
curl -sS --fail-with-body -H "Authorization: Bearer $(gh auth token)" \
  -o <issue.json> https://api.github.com/repos/<owner>/<repo>/issues/<issue-number>
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py extract <issue.json> <issue-body.md>
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py read <issue-body.md>
```

Use its Completion criteria, Out of scope, and the managed `<!-- implementation-plan:start -->`
block with its Decisions (under English or Japanese headings: 完了条件, 対象外, 確定した判断). When
`completion_criteria` is null, find the criteria by reading the body, and say so. When there is no linked issue,
layer 2 checks only the body against the diff.

Local state: when the current branch is the pull request's head branch, run
`python3 ${CLAUDE_PLUGIN_ROOT}/scripts/branch_sync.py` and compare its `head` with `headRefOid`.
Record unpushed commits (`relation` is `ahead` or `diverged`) and uncommitted changes (`dirty`). When the current branch is another
branch, skip the local comparison and say so.

## 2. Layer 1: GitHub state

These checks are mechanical. Apply them exactly.

- **Draft** — `isDraft: true` is a blocker.
- **Conflicts** — `mergeStateStatus: DIRTY` (or `mergeable: CONFLICTING`) is a blocker.
- **Behind base** — `mergeStateStatus: BEHIND` is a blocker: the base requires the branch to be up
  to date.
- **Checks** — run `gh pr checks <number> --required --json name,state,bucket`. A required check in
  bucket `fail` or `cancel` is a blocker; `pending` is a blocker until it finishes. When the
  repository reports no required checks, run the command without `--required` and treat failures
  as notes.
- **Reviews** — only when `reviewDecision` is not null. A null decision means the repository does
  not require reviews (common for solo projects): skip this check and say so in the report.
  Otherwise, `CHANGES_REQUESTED` or `REVIEW_REQUIRED` is a blocker. With `APPROVED`, compare the
  commit of the latest approving review (`reviews[].commit.oid`) with `headRefOid`; a difference
  means commits were pushed after approval, which is a blocker until re-reviewed.
- **Threads** — fetch review threads with
  `gh api graphql --paginate -f owner=<owner> -f repo=<repo> -F number=<number> -F query=@${CLAUDE_PLUGIN_ROOT}/queries/review_threads.graphql`
  and count those with `isResolved: false`, marking outdated ones. When reviews are
  required, any unresolved thread is a blocker; otherwise list them as notes. List them by link and
  gist only; judging their content is `/flow:revise`'s job.
- **Other** — `mergeStateStatus: BLOCKED` with no blocker above to explain it is a blocker from a
  rule this skill cannot see (for example a ruleset); report it as such.

## 3. Layer 2: the code against the issue

Run this layer with one read-only subagent that has none of this conversation's context, so the
session that wrote the code does not grade itself:

- `subagent_type`: `general-purpose` (not `fork`)
- input: repository root, pull request number and URL, base branch, `headRefOid`, the full pull
  request body, and the full issue body. Paste both bodies into the prompt itself; do not pass a
  file path for them. The subagent may not be allowed to read files in your scratchpad, and then
  this session ends up checking its own work
- instructions: do not edit files or touch GitHub; read the code at `headRefOid` (`git diff
  origin/<base>...<headRefOid>`, `git show <headRefOid>:<path>`); return facts with evidence, not a verdict

When `headRefOid` is not available locally, do not fetch; ask the user to fetch, or record layer 2
as unverified.

Require this response shape:

```markdown
## Completion criteria
- [criterion] met | not met | not verifiable statically — evidence (file:line, test name, or why)

## Recorded decisions
- [decision] followed | violated — evidence

## Scope
- [path or change] outside the plan or listed in Out of scope (対象外) — evidence; mentioned in the PR body: yes | no

## Pull request body
- [statement] accurate | inaccurate — evidence
```

The body check covers `Closes #N` versus `Refs #N`, `Breaking Changes`, `Verification`, and
`Review Points`.

Verify every `not met`, `violated`, out-of-scope, and `inaccurate` item yourself against the cited
evidence before using it. Drop items whose evidence does not hold.

## 4. Layer 3: local checks

Run the project's tests and static checks only when CI does not already run them for this pull
request, and only when local `HEAD` equals `headRefOid` with a clean working tree. Otherwise skip and
state why. A failure is a blocker.

## 5. Verdict

Assign the verdict with these criteria. Do not reinterpret them per run.

**BLOCKED** when any of these holds:

- a layer 1 blocker;
- a completion criterion is `not met` and the body says `Closes #N` (merging would close an
  unfinished issue);
- a recorded decision is `violated`;
- an out-of-scope change is not mentioned in the body;
- a layer 3 check fails;
- an item needed for the verdict is unverified (`UNKNOWN` merge state, layer 2 not run).

**READY WITH NOTES** when nothing blocks but any of these holds:

- failing non-required checks, or unresolved threads in a repository that does not require reviews;
- a completion criterion `not met` with `Refs #N`, or `not verifiable statically`;
- an inaccurate body statement other than `Closes`/`Refs`;
- out-of-scope changes the body mentions;
- items the body's `Review Points` leaves for the reviewer, such as unresolved self-review findings
  or candidate test removals;
- unpushed commits or uncommitted changes on the local branch.

**READY** otherwise.

## 6. Report

Lead with the verdict. Then list each blocker with its evidence and the next action:

- code or tests need fixing, or review threads need triage → `/flow:revise`;
- the body is inaccurate → `/flow:revise` (step 5) or a manual edit;
- conflicts or behind base → the user rebases or merges the base;
- commits after approval, or review missing → the user requests a review;
- checks pending → wait and run `/flow:gate` again;
- unpushed commits → the user pushes.

Then list the notes, the checks skipped with their reason (reviews not required, layer 3 covered by
CI, local branch differs), and confirm that nothing was changed.
