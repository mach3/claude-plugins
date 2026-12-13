## Summary

Extend `trust_own_issues_and_prs` in `agent-guard` to comments on your own issues and PRs in the current repository: `gh issue comment`, `gh pr comment`, and `close` / `reopen` with `-c` / `--comment`.

## Background

- With `trust_own_issues_and_prs` on, `create` and `edit` on your own issues and PRs already run without the hook asking. Comments still ask, because they "notify other people even on your own item".
- A comment carries the same risks as an edit that is already exempt: it notifies watchers, it is public in a public repository, and it can carry data out. Asking only for comments adds little protection.
- An agent that already shows the comment text and asks before posting gets a second prompt from the hook for the same action.

## Priority

Mid

## Changes

- With `trust_own_issues_and_prs` on, exempt these when the target issue or PR was authored by you on github.com, checked the same way as `edit` (one target, `gh <pr|issue> view --json author,url` compared with `gh api --hostname github.com user`), and belongs to the current repository (the one `gh repo view` picks), as for creation:
  - `gh issue comment` and `gh pr comment` with `-b` / `--body`, `-F` / `--body-file`, `--attach` and `--edit-last`
  - `gh pr close|reopen` and `gh issue close|reopen` with `-c` / `--comment`
- Keep asking for `--delete-last`, `-e` / `--editor` and `-w` / `--web`.
- Update the "Trusting your own issues and PRs" section of the `agent-guard` README.

## Out of scope

- Comments on issues and PRs authored by someone else, or in another repository: they keep asking.
- `gh pr review` (approve, request changes, comment): it keeps asking, since it bears on merging.
- The default behavior with `trust_own_issues_and_prs` off.

## Completion criteria

- [ ] With the option on, `gh issue comment <n> --body-file <file>` and `gh pr comment <n> --body-file <file>` on your own item run without asking.
- [ ] With the option on, `close` / `reopen` with `--comment` on your own item run without asking.
- [ ] Comments on someone else's item or on your own item in another repository, `gh pr review`, and `--delete-last` still ask, with the reason in the prompt.
- [ ] With the option off, nothing changes.

## Verification

- Unit tests in `plugins/agent-guard/tests` for the forms above, with `gh` lookups replaced as in the existing `edit` tests.

<!-- implementation-plan:start -->
## Implementation plan

### Approach

Comments reuse the existing author check (`_check_author`) and add one condition: the item must belong to the repository `gh` picks without arguments, the same repository creation is held to. The flags each comment subcommand accepts go into the `SUBCOMMANDS` table, so the parser's existing rules (unknown flags, refused flags, clustered short flags, `$`, globs, a single command) apply unchanged. Nothing changes while `trust_own_issues_and_prs` is off: `engine.evaluate` never calls `github.check` then.

### Decisions

- A comment is exempted only when the item belongs to the current repository (exempting own items in any repository was rejected: it would let comments notify maintainers of other repositories, such as an upstream project, without a prompt). This applies to `gh pr comment`, `gh issue comment`, and `close` / `reopen` with `-c` / `--comment`. `edit`, `ready`, and `close` / `reopen` without `--comment` keep today's check, with no repository condition.
- "Belongs to the current repository" compares the repository part of the item's `url` (from the existing `gh <kind> view --json author,url`) with the `url` from `gh repo view --json url`, without regard to case. The third lookup runs concurrently with the other two, within the existing `GH_BUDGET` (a separate `gh repo view` per item was rejected: the view already returns the item's URL).
- `--yes` is accepted, not refused (refusing it was rejected: it only acts together with `--delete-last`, which is refused; subtract-before-you-add).
- `--delete-last`, `-e` / `--editor`, `-w` / `--web` are refused, so they ask unless written `=false`, as the parser already treats refused booleans.
- A command that gives `-c` / `--comment` counts as a comment whatever its value, even an empty one (safe side: it only adds the repository condition).
- Comments get no `GH_REPO` check of their own (asking whenever `GH_REPO` is set, as creation does, was rejected: `gh <kind> view` follows `GH_REPO` and `gh repo view` without an argument does not, so the item and current URLs then differ and the command asks anyway).
- Not changed, with the reason: `--body-file <path>` and `--attach` stay accepted, as they already are on `create` and `edit` (a comment does not expose a file any more than an issue created with it); hook and shell environments that differ (`GH_REPO`, `GH_HOST`) stay a documented limitation, as for `edit`.

### Changes

| Path | Target | Responsibility |
|---|---|---|
| `plugins/agent-guard/hooks/agent_guard/github.py` | `SUBCOMMANDS` | Entries for `pr comment` / `issue comment`; `--comment` no longer refused on `close` / `reopen` |
| `plugins/agent-guard/hooks/agent_guard/github.py` | `Invocation`, `parse` | Record whether the command posts a comment |
| `plugins/agent-guard/hooks/agent_guard/github.py` | `_check_author` | For comments, also require the item to be in the current repository |
| `plugins/agent-guard/hooks/agent_guard/github.py` | module docstring | Describe comments and the repository condition |
| `plugins/agent-guard/tests/test_github.py` | `ParseTest`, `AuthorTest`, `EvaluateTest` | Cover the forms above |
| `plugins/agent-guard/README.md` | option table, "Trusting your own issues and PRs", Limitations | Describe what is now exempted and what still asks |
| `plugins/agent-guard/.claude-plugin/plugin.json` | `trust_own_issues_and_prs.description` | Mention comments in the current repository |

### Steps

1. **Parse comment commands**
   - Target: `github.py` `SUBCOMMANDS`, `Invocation`, `parse`
   - Change:
     - Add `("pr", "comment")` and `("issue", "comment")`, with the flags of gh 2.106.1:
       - values: `--attach`, `-b --body`, `-F --body-file`
       - booleans: `--create-if-none`, `--delete-last`, `-e --editor`, `--edit-last`, `-w --web`, `--yes`
       - refused: `--delete-last`, `--editor`, `--web`
       - selectors: `(0, 1)` for pr (no selector means the current branch's PR, as for `gh pr edit`), `(1, 1)` for issue
     - Stop refusing `--comment` on `close` / `reopen`.
     - Add a `comments` flag on `Invocation`: true when the subcommand is `comment` or the long name `--comment` was parsed.
   - Reference: the existing `("pr", "edit")` entry and the refused handling at `parse` (`long in spec.refused ...`)
   - Check: the flag and selector cases in step 3 that need no lookup to decide

2. **Hold comments to the current repository**
   - Target: `github.py` `_check_author`
   - Change:
     - When `invocation.comments`, run `gh repo view --json url` as a third concurrent lookup, as `_check_repo` does. Without comments, run exactly the two lookups of today.
     - Check the author first, as today. Then, for comments only:
       - require the current URL to match `GITHUB_REPO_URL`, otherwise `NotExempt("the current repository is not on github.com")`
       - take the item's repository URL as its `url` without the last two path segments, and compare it with the current URL without regard to case; when they differ, `NotExempt(f"the {NOUN[kind]} is in {item_repo}, not the current repository {current_url}")`
     - Return `f"commenting on your own {NOUN[kind]} in the current repository"` for comments, and today's `f"editing your own {NOUN[kind]}"` otherwise.
   - Reference: `_check_repo` (`_repo_url`, `GITHUB_REPO_URL`, the concurrent `ThreadPoolExecutor` lookups)
   - Check: an `edit` still makes exactly the two lookups (`ParseTest.test_lookup_uses_the_selector_and_repo_as_given` passes unchanged)

3. **Tests**
   - Target: `tests/test_github.py`
   - Change:
     - `test_forms_that_are_never_exempted_query_nothing`: remove the comment and `close` / `reopen -c` forms the change exempts. Add, with no lookup: `gh pr comment 3 --delete-last`, `gh pr comment 3 -e`, `gh pr comment 3 --web`, `gh pr comment 1 2 -b x`, `gh issue comment -b x`, `gh issue comment 5 --delete-last --yes`. Keep `gh pr review 3 --approve`.
     - New `ParseTest` case: comment forms make the three lookups (`view` with selector and `--repo` as given, `api user`, `repo view --json url`) and are exempt, for `gh pr comment 3 -b x`, `gh pr comment -F - <<'EOF'…EOF` (no selector), `gh pr comment 3 --edit-last --create-if-none -b x`, `gh pr comment 3 -b x --delete-last=false --yes`, `gh pr close 3 -c bye`, `gh pr reopen 3 --comment=hi`, and for issue `gh issue comment 5 -b x`, `gh issue close 5 -c x -r completed`, `gh issue reopen 5 -c x`.
     - New `AuthorTest` cases: a comment on your own item in another repository (`StubGh(url="https://github.com/o/other/issues/3")`) is not exempt and gives the "is in …, not the current repository …" reason; an item URL that differs from the current one only in case is exempt; a comment on someone else's item gives the existing author reason; a failing `gh repo view` keeps the ask; a plain `edit` on your own item in another repository stays exempt; `gh pr comment 3 -R o/r -b x` passes `--repo o/r` to the view and is exempt.
     - `EvaluateTest`: add own comments to `test_own_items_are_let_through`, and comment / `close -c` commands to `test_option_off_changes_nothing`.
   - Reference: `StubGh` (its `repo view` answer and its default item URL in `o/r` already fit), `CreateWithRepoTest`
   - Check: `cd plugins/agent-guard/tests && python3 -m unittest -v` passes

4. **Docs**
   - Target: module docstring of `github.py`; `README.md`; `plugin.json`
   - Change:
     - README "Trusting your own issues and PRs": add a bullet for `gh pr comment` / `gh issue comment` and `close` / `reopen` with `-c` / `--comment` on your own item in the current repository (the third lookup `gh repo view --json url`, compared without regard to case). In "Everything else keeps asking", replace the `gh pr comment|review` / `gh issue comment` bullet with `gh pr review`, because it bears on merging; replace the `close` / `reopen` `--comment` bullet with comments on your own item in another repository and `--delete-last`, `-e` / `--editor`, `-w` / `--web` on comments; keep `gh pr close -d`.
     - README option table and `plugin.json` description: mention commenting on your own issues and PRs in the current repository.
     - README Limitations: comments cost three lookups, run at the same time.
     - Docstring: the first sentence and the "Edits" paragraph also cover comments and their repository condition.
     - README: the section's opening sentence ("creates or edits an issue or PR") also names comments; the Limitations bullet on "The current repository" in a fork clone also covers comments on your own items in the parent repository.
   - Check: `grep -n "notify other people even on your own item" plugins/agent-guard/README.md` finds nothing

### Testing and verification

- [ ] `test_forms_that_are_never_exempted_query_nothing`: refused comment flags, wrong selector counts and `gh pr review` ask without any lookup
- [ ] New `ParseTest` case: own comments and `close` / `reopen --comment` in the current repository are exempt, with the three lookups
- [ ] New `AuthorTest` cases: another repository and someone else's item ask with their reasons; `edit` keeps no repository condition
- [ ] `EvaluateTest`: allowed with the option on, unchanged with it off
- [ ] `cd plugins/agent-guard/tests && python3 -m unittest -v`

### Risks

- A test that asserts the exact lookups of an `edit` would catch a third lookup added for all commands; keep the third lookup to comments only.
- The README and `plugin.json` still saying comments always ask would mislead users who turn the option on; step 4's `grep` guards the main sentence.
<!-- implementation-plan:end -->
