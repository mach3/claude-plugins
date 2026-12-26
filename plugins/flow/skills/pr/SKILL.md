---
name: pr
description: Draft a GitHub pull request for the current branch from its commits, diff, and the conversation that produced them, present the exact draft for review, and create the pull request only after explicit approval. Use when the user says "/flow:pr", "open a pull request", "create a PR" or "write up a pull request"; do not use to update an existing pull request, commit, or push.
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/stage.py:*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/branch_ids.py:*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py:*)
---

# PR

Turn the current branch into a pull request whose description explains not only what changed but why. Treat creation as an external mutation: drafting is always allowed, but creation requires approval of the exact draft.

Run each `python3` script command in this skill exactly as written, as a Bash call of its own, with no
variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a
permission prompt.

## Boundaries

- Never commit, stage, push, rebase, or otherwise modify the branch or its history. If the branch is not on the remote, ask the user to push and wait.
- Never create a pull request that was not shown to and approved by the user in its final form.
- Do not invent rationale. Every statement about why a change was made must come from the conversation, the commits, or the repository.
- Write for readers outside this conversation and possibly outside the organization: no personal names, no verbatim internal exchanges, no secrets.

## 1. Resolve the branch and its state

Determine the repository and its default branch with a read-only command such as `gh repo view --json nameWithOwner,defaultBranchRef`. Never guess between plausible repositories.

Check, in this order, and stop with a clear report on the first failure:

1. An open pull request already exists for the branch (`gh pr view --json url,number,state` shows `state` `OPEN`) → report its URL and stop. A closed or merged one does not stop this skill. This skill creates; it does not update.
2. The steps before this one are done:

   ```bash
   python3 ${CLAUDE_PLUGIN_ROOT}/scripts/stage.py --repo <owner/repo> --default-branch <default> --for pr
   ```

   When its `need` is not empty, fetch every entry in the same turn, each into its own file in the session's scratchpad, with `curl -sSL --fail-with-body -H "Authorization: Bearer $(gh auth token)" -o <file> "<url>"`, then run it again adding `<flag> <file>` for each entry. The only file it can ask for is the issue the branch is named for; "2. Gather context" reads that same file. When `curl` or the script fails, stop and report its message.

   Each entry of `missing` is a step to do first. Tell the user the step: a `skill` command as it is, a `manual` action in words (with `facts.error` for `check_remote`).
   - Any entry with `skippable` false stops the skill, even when the user said to proceed. Do not push.
   - A `commit` entry counts only when the uncommitted changes belong to this work. When they do not, drop it and say so in the final report.
   - Any other entry with `skippable` true stops the skill unless the user has explicitly said to proceed, in the arguments, earlier in the conversation, or in reply to the stop. Then continue, and name the skipped step in the final report, not in the pull request body.

Use the repository's default branch as the base unless the user names another.

## 2. Gather context

Collect, read-only:

- commits on the branch (`git log origin/<base>..HEAD`) and the full diff (`git diff origin/<base>...HEAD`); the local `<base>` can be stale in a worktree;
- the identifiers in the branch name, from `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/branch_ids.py`: the GitHub issue number is `linked_issue` (set only for `<type>/<number>-…`), and a Jira-style key is `prefix` when `prefix_kind` is `ticket`;
- the linked GitHub issue, when there is a `linked_issue` — its body, including the Completion criteria and the managed `<!-- implementation-plan:start -->` block with its Decisions (or their Japanese headings, 完了条件 and 確定した判断). Read it from the file step 1 fetched:

  ```bash
  python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py extract <issue.json> <issue-body.md>
  python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py read <issue-body.md>
  ```

  `read` lists the `completion_criteria` and the plan's sections under either heading language. When `completion_criteria` is null, find the criteria by reading the body, and say so;
- the conversation in this session, when the work was done here — decisions taken and why, alternatives rejected, constraints the user imposed, deliberate scope exclusions, and pitfalls discovered;
- the `/flow:polish` report in this session, when there is one (directly or from `/flow:build`) — fixes no review has seen, review findings not applied with their reason and whether they still need a decision, untested behaviors its fixes added, off-list tests flagged, required cases left without a test, cases only a live run or reading can check and critical gaps left over the caps from `/flow:test-essentials`, and checks skipped with their residual risk. When the session holds more than one report, leave out a fix no review had seen once a later run whose base predates it ran its defect review, a skipped check once it has run on the final code, and any other item only once it was fixed, decided or shown to be wrong: a later run that does not raise it again has not settled it. A decision whose change is still to be made stays, as a pending decision (step 3).

The diff says what changed; the issue and the conversation say why. Prefer the conversation where the two disagree, since it reflects decisions made during implementation. When the work was not done in this session, draft from the issue, commits, and diff, and omit sections that would be speculation, other than `Review Points` and `Open Items`.

Check each completion criterion in the issue against the diff and the verification actually performed. In `Verification`, state which criteria are met and how, and list any that are not met or not verified. If a criterion is not met, use `Refs #N` instead of `Closes #N` unless the user decides otherwise.

Write each criterion verified by a live check in this session, and each one left unverified, as the `## Recorded checks` section of `${CLAUDE_PLUGIN_ROOT}/skills/gate/SKILL.md` says; `/flow:gate` counts nothing else as a live check. Ask for anything a record needs that nobody stated together with the draft in step 4. The rest of `Verification` stays free-form.

## 3. Draft the pull request

Title: follow the repository's evident pull request title style (check recent merged pull requests when unsure); otherwise a short, specific summary of the change.

Body: if the repository has `.github/PULL_REQUEST_TEMPLATE.md`, fill that template. Otherwise use this one:

```markdown
Closes #42
ref: PROJ-123

## Summary

(What changed and why, in 2–3 sentences.)

## Design Decisions

- (Decision and its reason. Include rejected alternatives, and scope exclusions the user, the issue or its plan decided.)

## Breaking Changes

- (Changes that break callers, data, configuration, or dependencies.)

## Verification

- (Commands run and their results; records of live checks; completion criteria not verified and why.)

## Review Points

- (A place the reviewer should look at closely, and why.)

## Open Items

- (What still needs a decision: an open question, a review finding not applied, a skipped check and its residual risk, a limit nobody but the agent decided.)
```

Rules:

- Emit the header lines only for identifiers actually found in the branch name; omit each line otherwise. Write `ref:` only for a ticket prefix, and when `confirm_prefix` is true, ask the user first whether it is a ticket (a word such as `UTF-8` looks like one). Use `Closes #N` only when the pull request completes the issue; use `Refs #N` when it does not.
- Omit `Design Decisions` when the conversation holds no material, and `Breaking Changes` when there are none. Keep the other sections, with `- None.` under `Review Points` or `Open Items` when it has no item. This rule is for the template above only.
- Sort items between `Review Points` and `Open Items`, and word their headings, as the `## Review Points and Open Items` section of `${CLAUDE_PLUGIN_ROOT}/skills/gate/SKILL.md` says.
- In a body filled from the repository's template, follow that section's **Headings** and **Writing** rules, and append a section they add at the end. Open items go under `Open Items` even when the template has a similar section under another name, such as `Known issues`.
- Record final decisions, not the path to them, unless a reversal itself is useful to the reviewer.
- List every item from the `/flow:polish` report that belongs in `Review Points` or `Open Items`, one item each, so reviewers and `/flow:gate` can see it. Leave its other findings not applied out of the body. When the report is not in this session, do not reconstruct it. A check skipped outside `/flow:polish`, such as in `/flow:build`, goes in `Open Items` too, and so does a limit or scope exclusion that only the agent chose. A completion criterion with no live check does not: it stays in `Verification` only. Neither does a case only a live run or reading can check: write it in `Verification` as that section of gate says.
- Use the language of the repository's existing pull requests; default to the user's language. In Japanese, head the verification section `検証方法`, one of the headings `/flow:gate` reads records under.

## 4. Present for approval

Show the complete proposed operation: repository, base and head branches, title, the full rendered body, and any labels, reviewers, assignees, or draft flag the user requested. When no `/flow:polish` report is in this session, say so, and ask whether it left anything open that belongs in `Open Items`, whether it made fixes no review has seen, and whether it left out cases only a live run or reading can check. Then ask for explicit approval, saying that the reply has to answer that question too. If an approval leaves any of its three parts unanswered, ask those again alone, and do not create the pull request until they are answered, because an unanswered part would be published as `- None.` or, for the cases left out, not at all. An answer that there is none of these completes that approval. Any other answer changes the draft: the fixes the user names go in `Review Points`, the cases left out go in `Verification`, what was left open goes in `Open Items`, and so does an answer that the user does not know or that `/flow:polish` did not run, as a skipped check with its residual risk. Once answered, do not ask it again with the revised draft.

The request to open a pull request is not approval of a draft the user has not seen. Any requested edit invalidates prior approval: apply it, show the entire revised draft, and ask again.

## 5. Create after approval

Write the approved body to a file in the scratchpad directory and create exactly the approved pull request:

```bash
gh pr create --repo <owner/repo> --base <base> \
  --title '<title>' --body-file <path>
```

Put the title in single quotes, writing each `'` in it as `'\''`, so the shell expands nothing in it.

Do not pass `--head`. gh uses the current branch, which step 1 confirmed is pushed and matches the remote. `--head` can name another branch or a fork, so command guards such as agent-guard keep asking whenever it appears.

Pass only metadata that appeared in the approved draft. Do not add labels, reviewers, assignees, projects, or `--draft` that were not shown.

If creation fails, report the error without altering the approved content. If it is unclear whether creation succeeded, check `gh pr view` before retrying so a duplicate is not opened.

On success, report the pull request URL and number, any step skipped in step 1, and the next step. Take the next step from the stage:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/stage.py --repo <owner/repo> --default-branch <default>
```

When its `need` is not empty, fetch every entry in the same turn, each into its own file in the session's scratchpad, with `curl -sSL --fail-with-body -H "Authorization: Bearer $(gh auth token)" -o <file> "<url>"`, then run it again adding `<flag> <file>` for each entry. When `curl` or the script fails here, report the failure as the next step being unknown. Report the stage and its `next`, normally `pr_open` → `/flow:gate`. When the stage is `uncommitted` because the tree was dirty (a skipped `commit`, or changes that are not this work's), report instead that the pull request is open and the next step is `/flow:gate`, and note the uncommitted changes separately. Then stop.
