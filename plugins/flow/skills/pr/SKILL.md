---
name: pr
description: Draft a GitHub pull request for the current branch from its commits, diff, and the conversation that produced them, present the exact draft for review, and create the pull request only after explicit approval. Use when the user says "/flow:pr", "open a pull request", "create a PR" or "write up a pull request"; do not use to update an existing pull request, commit, or push.
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/branch_sync.py:*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/branch_ids.py:*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py:*)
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

Determine the repository with a read-only command such as `gh repo view --json nameWithOwner,defaultBranchRef`. Never guess between plausible repositories.

Run `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/branch_sync.py`. It prints the current `branch`, the `default_branch`, whether the working tree is `dirty`, and the branch's `relation` to its copy on origin. Confirm the current branch is not the default branch. Then check, in this order, and stop with a clear report on the first failure:

1. An open pull request already exists for the branch (`gh pr view --json url,number,state` shows `state` `OPEN`) → report its URL and stop. A closed or merged one does not stop this skill. This skill creates; it does not update.
2. `dirty` is true and the changes belong to this work → report them and stop; the user decides whether to commit first.
3. `relation` is not `equal` → ask the user to push, then re-check. Do not push. For `unknown`, report `error` when it is set: the remote could not be reached.

Use the repository's default branch as the base unless the user names another.

## 2. Gather context

Collect, read-only:

- commits on the branch (`git log origin/<base>..HEAD`) and the full diff (`git diff origin/<base>...HEAD`); the local `<base>` can be stale in a worktree;
- the identifiers in the branch name, from `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/branch_ids.py`: the GitHub issue number is `linked_issue` (set only for `<type>/<number>-…`), and a Jira-style key is `prefix` when `prefix_kind` is `ticket`;
- the linked GitHub issue, when there is a `linked_issue` — its body, including the Completion criteria and the managed `<!-- implementation-plan:start -->` block with its Decisions (or their Japanese headings, 完了条件 and 確定した判断). Read it through a file in the session's scratchpad:

  ```bash
  curl -sS --fail-with-body -H "Authorization: Bearer $(gh auth token)" \
    -o <issue.json> https://api.github.com/repos/<owner>/<repo>/issues/<number>
  python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py extract <issue.json> <issue-body.md>
  python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py read <issue-body.md>
  ```

  `read` lists the `completion_criteria` and the plan's sections under either heading language. When `completion_criteria` is null, find the criteria by reading the body, and say so;
- the conversation in this session, when the work was done here — decisions taken and why, alternatives rejected, constraints the user imposed, deliberate scope exclusions, and pitfalls discovered;
- the `/flow:polish` report in this session, when there is one (directly or from `/flow:build`) — review findings not applied with their reason, off-list tests flagged and critical gaps left over the caps from `/flow:test-essentials`, and checks skipped with their residual risk.

The diff says what changed; the issue and the conversation say why. Prefer the conversation where the two disagree, since it reflects decisions made during implementation. When the work was not done in this session, draft from the issue, commits, and diff, and omit sections that would be speculation.

Check each completion criterion in the issue against the diff and the verification actually performed. In `Verification`, state which criteria are met and how, and list any that are not met or not verified. If a criterion is not met, use `Refs #N` instead of `Closes #N` unless the user decides otherwise.

## 3. Draft the pull request

Title: follow the repository's evident pull request title style (check recent merged pull requests when unsure); otherwise a short, specific summary of the change.

Body: if the repository has `.github/PULL_REQUEST_TEMPLATE.md`, fill that template. Otherwise use this one:

```markdown
Closes #42
ref: PROJ-123

## Summary

(What changed and why, in 2–3 sentences.)

## Design Decisions

- (Decision and its reason. Include rejected alternatives and deliberate scope exclusions.)

## Breaking Changes

- (Changes that break callers, data, configuration, or dependencies.)

## Verification

- (Commands run and their results; manual checks performed; anything not verified and why.)

## Review Points

- (Where reviewer attention is wanted; open questions.)
```

Rules:

- Emit the header lines only for identifiers actually found in the branch name; omit each line otherwise. Write `ref:` only for a ticket prefix, and when `confirm_prefix` is true, ask the user first whether it is a ticket (a word such as `UTF-8` looks like one). Use `Closes #N` only when the pull request completes the issue; use `Refs #N` when it does not.
- Omit `Design Decisions` when the conversation holds no material, and `Breaking Changes` when there are none. Keep the other sections.
- Record final decisions, not the path to them, unless a reversal itself is useful to the reviewer.
- List every unresolved item from the `/flow:polish` report in `Review Points`, so reviewers and `/flow:gate` can see it. When the report is not in this session, do not reconstruct it.
- Use the language of the repository's existing pull requests; default to the user's language.

## 4. Present for approval

Show the complete proposed operation: repository, base and head branches, title, the full rendered body, and any labels, reviewers, assignees, or draft flag the user requested. Then ask for explicit approval.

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

If creation fails, report the error without altering the approved content. If it is unclear whether creation succeeded, check `gh pr view` before retrying so a duplicate is not opened. On success, report the pull request URL and number, then stop.
