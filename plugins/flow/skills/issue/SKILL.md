---
name: issue
description: Draft a GitHub issue from the user's arguments or the conversation, show the whole draft, and file it only after explicit approval. Writes Japanese or English headings to match the repository's existing issues. Use when the user says "/flow:issue <content>", "file an issue", "make this an issue" or "draft an issue"; do not use to plan or implement an issue.
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py:*)
---

# Issue

Turn the user's request and the conversation into an actionable GitHub issue. Creating an issue is
an external change: **drafting is always allowed, but filing needs approval of that exact draft**.

Run each `python3` script command in this skill exactly as written, as a Bash call of its own, with no
variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a
permission prompt.

## Principles

These apply to the issue whatever the tone of the conversation. When the user explicitly asks for
another style, follow it (except for getting approval).

1. **Keep it short**: the title is the shortest wording that says what to do at a glance. The body
   holds only what is needed: no lists of version numbers, repeated background, or long preambles.
2. **Write in standard written language**: the title and body are always in standard written
   language, independent of the conversation's dialect or casual tone.
3. **Get approval before filing**: before running `gh issue create`, show the target repository,
   the title and the whole body, and get an explicit go for that content. See
   [Get approval](#3-get-approval).

## Invocation

- **With arguments**: `/flow:issue <task>` builds the issue from the argument text.
- **Without arguments**: `/flow:issue` infers the issue from the conversation so far and the current
  working context.

## 1. Gather context

### Target repository

Use the repository given in the arguments, or else the current one. Confirm it with a read-only
command such as `gh repo view --json nameWithOwner -q .nameWithOwner` when needed. **When more than
one repository is plausible, ask instead of guessing.**

### Heading language

Match the headings of the repository's existing issues. Fetch the recent issues into the session's
scratchpad and let the script decide:

```bash
curl -sS --fail-with-body -H "Authorization: Bearer $(gh auth token)" \
  -o <issues.json> "https://api.github.com/repos/<owner>/<repo>/issues?state=all&per_page=30"
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/issue_body.py heading-set <issues.json>
```

It prints `heading_set`: `ja` or `en` from the newest issue that uses one of the heading sets, or
else from the language of the newest non-empty issue. When it prints null (no issues yet), or
`curl` fails, use the language of the conversation.

### What to extract

From the arguments, the conversation and read-only investigation of the repository, establish:

- what changes
- why it is needed
- the history, observations and constraints that led to the task
- the intended scope, and what is easy to mistake as in scope
- completion criteria that can be observed and judged, and how to verify them
- known dependencies, risks and references
- the priority (`High` / `Mid` / `Low`)

### When information is missing

- Ask only for **information without which the task cannot be carried out**. Do not ask about every
  empty field.
- Do not invent facts. State what is genuinely uncertain, or drop an optional section that could
  only hold a placeholder.
- When the priority cannot be told from the arguments or the conversation, ask it together with the
  other essential questions. Do not assume a default.

## 2. Draft

Write the title in the heading language, short and specific. Follow the repository's issue style
when one is evident.

Use this template, with the headings of the chosen language:

```markdown
## Summary

<!-- What the task is: the expected change or outcome, briefly -->

## Background

<!-- Why it is needed: how the issue came about, the current problem, the facts to judge by, as bullets -->

## Priority

<!-- High / Mid / Low -->

## Changes

- <!-- What to do, concretely -->

## Out of scope

- <!-- Only when something is easy to mistake as in scope -->

## Completion criteria

- [ ] <!-- Observable, judgeable criteria; at least two -->

## Verification

- <!-- Tests, check steps, or how to inspect the result -->

## Notes

<!-- Only for dependencies, risks, references, and related issues, designs or specs -->
```

Heading names:

| key | English | Japanese |
|---|---|---|
| `summary` | Summary | 概要 |
| `background` | Background | 背景・経緯 |
| `priority` | Priority | 優先度 |
| `changes` | Changes | 対応内容 |
| `out_of_scope` | Out of scope | 対象外 |
| `completion_criteria` | Completion criteria | 完了条件 |
| `verification` | Verification | 検証方法 |
| `notes` | Notes | 補足 |

Rules for the template:

- **Remove every HTML comment.** Drop optional sections (Out of scope, Verification, Notes) with
  their headings when they carry nothing useful.
- Keep Out of scope when stating the boundary prevents a misunderstanding.
- Completion criteria describe **an observable result**, not the implementation steps reworded.
- List references and related issues only when the conversation or the repository backs them.

## 3. Get approval

Before filing, show the operation **in full**:

- the target repository
- the title
- the body (the whole text as it will be rendered)
- any label, assignee, milestone or project to set

Then ask for explicit approval. Judging approval:

- **The first request to file an issue is not approval of a draft the user has not seen.**
- An affirmative such as "file it as is" or "OK" counts as approval **only when it refers to the
  latest complete draft**.
- Style instructions such as "more concisely" and change requests are not approval. After applying
  them, **show the whole draft again and ask again**. Never combine a revision and the filing in one
  step.
- When it is unclear whether the user approved, do not file; ask.

## 4. File

Create exactly the approved content with `gh issue create`.

- Do not embed the body in the shell command. Write it to a file in the scratchpad and pass it with
  `--body-file`.
- Pass `--repo`, `--title` and the approved metadata explicitly.
- Do not add a label, assignee, milestone or project that was not in the approved draft.

```bash
gh issue create --repo <owner/repo> --title '<title>' --body-file <path>
```

Put the title in single quotes, writing each `'` in it as `'\''`, so the shell expands nothing in it.

On failure:

- When authentication, repository access or metadata validation fails, report the failure without
  changing the approved content.
- When it is unclear whether the issue was created, check the repository before retrying, so no
  duplicate is filed. If the doubt remains, ask the user before the next change.

On success, report the issue's URL and number. Make no further change to the repository unless the
user asks for one.

## 5. Add to a project (after filing, optional)

After filing, if the repository owner has GitHub Projects available, ask whether to add the issue.
Never add it on your own.

1. Get the owner of the repository the issue was filed in: `gh repo view <owner/repo> --json owner --jq .owner.login`
2. List the projects: `gh project list --owner <owner> --format json --jq '.projects[] | {number, title, closed}'`
   - Leave out `closed: true`.
   - **No candidates**: end without asking.
   - **The command fails** (for example, the token lacks the `project` scope): do not try to add it;
     say in one line that it failed and that `gh auth refresh -s project` fixes it, then end.
3. With candidates, ask with the **AskUserQuestion tool**. List the project titles as options and
   end with "Don't add". With many candidates, pick the three most related to the issue (the rest
   can be named through "Other"). When "Don't add" is chosen, do nothing.
4. Add it to the chosen project: `gh issue edit <number> --repo <owner/repo> --add-project "<project title>"`. On
   success, report the project in one line. On failure, pass the error on as it is, and do not add
   the issue to another project instead.

## Out of scope

- **Duplicate-issue checks**: tasks are assumed independent. The check after an uncertain creation
  (step 4) still runs.
- **Automatic labels, assignees or milestones**: only those shown in the draft and approved are set.
  Anything else is left to the user.
