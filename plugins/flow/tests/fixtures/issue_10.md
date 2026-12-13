## Summary

With `trust_own_issues_and_prs` on, let `gh pr create` and `gh issue create` through without confirmation when `-R` / `--repo` names the current repository, as if the flag were not given.

## Background

- #5 never exempts creation with `-R` / `--repo`, because the flag can point at any repository (`github.py`: "gh pr create with --repo is never exempted").
- Skills that create issues and pull requests pass `--repo` explicitly so the target is never guessed. With them the option does nothing: the first `gh pr create` after turning it on (#9) still asked for confirmation.
- Fixing it in agent-guard was chosen over dropping `--repo` from those skills: the explicit target is the safer habit, and the exemption should follow what the command does, not how it is written.

## Priority

Mid

## Changes

- Exempt `gh pr create` / `gh issue create` with a single `-R` / `--repo` when its value names the same github.com repository that the command would use without the flag. All other conditions stay: for `gh pr create`, `-H` / `--head` still asks and the branch must still be pushed and equal to its upstream.
- Accept `OWNER/REPO`, `github.com/OWNER/REPO`, an `https://github.com/` URL and `git@github.com:OWNER/REPO`, compare without regard to case, and treat any other host or form as not matching.
- When the current repository cannot be determined (no remote, gh failing or too slow), keep the ask, with a reason in the `[trust_own_issues_and_prs: …]` suffix.
- When `GH_REPO` is set in the hook's environment, keep the ask on `gh pr create` / `gh issue create` with or without `--repo`, because gh then creates in `GH_REPO` rather than the repository the remotes give.
- Update the README's "Trusting your own issues and PRs" section.

## Out of scope

- Edits with `--repo`, which already work through the author lookup.
- Changing the skills that pass `--repo`.
- GitHub Enterprise hosts.

## Completion criteria

- [ ] With the option on, `gh pr create --repo <current repo> …` on a pushed branch and `gh issue create --repo <current repo> …` run without confirmation.
- [ ] `--repo` naming another repository or another host, or given more than once, still asks, with the reason in the suffix.
- [ ] When the current repository cannot be determined, the command asks.
- [ ] With `GH_REPO` set, `gh pr create` and `gh issue create` ask, with or without `--repo`.
- [ ] With the option off, every decision is unchanged, and the existing tests pass unchanged except those that expect creation with `--repo` to always ask.

## Verification

- Unit tests with gh stubbed: the value forms, case differences, another repository, another host, `GH_REPO` set, and lookup failure and timeout.
- With the option on, a real `gh pr create --repo mach3/claude-plugins` from this repository runs without a prompt (checked when this issue's PR is opened).

## Notes

- Fork checkouts are where "the repository the command would use" is least obvious (`origin` is the fork, the default may be the parent). The comparison should follow gh's own choice of default repository rather than read `origin`.

<!-- implementation-plan:start -->
## Implementation plan

### Approach

Treat "creating in the current repository" as one condition that both forms of creation must meet, instead of adding `--repo` as a special case on top of the old "without `--repo`" rule. With `--repo`, the hook lets gh resolve both sides with `gh repo view`: the repository gh picks without the flag, and the repository the value names. It compares the two canonical URLs. With `GH_REPO` set, gh creates somewhere the remotes do not decide, so every creation asks. Everything stays inside `plugins/agent-guard/hooks/agent_guard/github.py`. `engine.py`, `config.py` and the edit path (`_check_author`) are not touched.

### Decisions

- The current repository is whatever `gh repo view --json url` (no argument) returns. It follows `gh repo set-default` and gh's own choice among several remotes, so several remotes do not by themselves ask. (Rejected: asking whenever there is more than one remote. With several remotes and no default set, gh picks one without error, as `gh issue list` showed, and creation without `--repo` already follows that choice.)
- gh resolves the value, through `gh repo view <value> --json url`. The hook only compares the two returned URLs. (Rejected: parsing the value into owner and repository in the hook. The hook cannot reproduce gh's default host for a host-less `OWNER/REPO` (`GH_HOST`, a single authenticated host), and would let a command through that goes to another host.)
- Before any lookup, the value must fully match one of these forms: `OWNER/REPO`, `github.com/OWNER/REPO`, `https://github.com/OWNER/REPO` with an optional `.git` and an optional trailing `/`, or `git@github.com:OWNER/REPO` with an optional `.git`. The host matches without regard to case. The scheme, `git@` and the rest are literal. `OWNER` and `REPO` are `[A-Za-z0-9_.-]+` and must not start with `-`. Anything else asks without calling gh: an empty value, another host, `http://`, `ssh://`, a port, userinfo other than `git@`, `www.github.com`, and an extra path segment. (Rejected: accepting every form gh accepts, which subtract-before-you-add counts as speculative. The skills pass `OWNER/REPO`, and a stray form only costs a prompt.)
- Both returned URLs must fully match `https://github.com/<owner>/<repo>`. They are compared lowercased.
- When `GH_REPO` is non-empty in the hook's environment, `gh pr create` and `gh issue create` ask, with or without `--repo`, before any git or gh call. This is the user's decision. Without `--repo`, gh would otherwise create in `GH_REPO`, which `gh repo view` ignores, so the hook could not see the target.
- The ask reasons are fixed strings, so the tests can assert them:
  - `GH_REPO is set, so gh may create it in another repository`
  - `--repo must name a github.com repository as OWNER/REPO, github.com/OWNER/REPO, an https://github.com/ URL or git@github.com:OWNER/REPO: <value>`
  - `cannot read the repository from gh repo view`
  - `the current repository is not on github.com`
  - `--repo names <url>, which is not on github.com`
  - `--repo names <target url>, not the current repository <current url>`

  Lookup failures and timeouts keep the existing `_gh` messages, with the label `gh repo view`. The reason on success stays `creating a PR in the current repository` / `creating an issue in the current repository`.
- `--repo` with `gh pr create` runs the existing upstream and `HEAD` checks first, and the gh lookups only after they pass. No gh call is made for a branch that would be pushed.
- Duplicate `-R` / `--repo` keeps asking through the existing check in `parse()`. `--head` stays refused.
- Out of scope: edits with `--repo`, the skills, GitHub Enterprise, and the edit path's lookups when the remotes point at another host. The no-argument `gh pr view` has the same issue today. It asks in the end, because the URL check fails.

### Files to change

| Path | Target | Responsibility |
|---|---|---|
| `plugins/agent-guard/hooks/agent_guard/github.py` | module docstring, `SUBCOMMANDS`, `_check_create`, new `_check_repo`, `GH_BUDGET` comment | the `GH_REPO` ask, the `--repo` comparison, and accurate rationale text |
| `plugins/agent-guard/tests/helpers.py` | module-level environment cleanup | tests do not depend on the developer's `GH_REPO` / `GH_HOST` |
| `plugins/agent-guard/tests/test_github.py` | `StubGh`, `ParseTest.test_forms_that_are_never_exempted_query_nothing`, `CreateTest`, `EvaluateTest` | stub `gh repo view`, move tests of the old behavior, add tests of the new behavior |
| `plugins/agent-guard/README.md` | the "Trusting your own issues and PRs" section, Limitations | describe the new exemption, its asks, the lookup count and timing, and `GH_REPO` |

### Steps

1. **Make the test fixtures able to express the new behavior**
   - Target: `tests/helpers.py`; `StubGh` in `tests/test_github.py`
   - Change:
     - In `helpers.py`, remove `GH_REPO` and `GH_HOST` from `os.environ` at import, in the same place as the existing `CLAUDE_PLUGIN_OPTION_*` removal.
     - Give `StubGh` an answer for `gh repo view [<value>] --json url`, which it does not have today. Both the current repository's URL and the URL for each value can be set per test. By default every `repo view` answers `https://github.com/o/r`. The existing `fail` / `returncode` paths apply to every call.
   - Check: the existing suite still passes, since no production code has changed yet. Run `python3 -m unittest -v` in `plugins/agent-guard/tests`.

2. **Ask on every creation when `GH_REPO` is set**
   - Target: `_check_create` in `github.py`
   - Change: first thing, for both kinds, if `os.environ.get("GH_REPO")` is non-empty, raise `NotExempt("GH_REPO is set, so gh may create it in another repository")`.
   - Check: new tests in `CreateTest`. With `mock.patch.dict(os.environ, {"GH_REPO": "o/r"})`, `gh issue create -t x`, `gh pr create --fill` and `gh issue create -R o/r -t x` all return that reason and make no gh call (`stub.calls == []`). With `GH_REPO` set to the empty string, `gh pr create --fill` is still exempt.

3. **Exempt creation whose `--repo` names the current repository**
   - Target: `SUBCOMMANDS` and `_check_create` in `github.py`; new `_check_repo(repo, cwd)`
   - Change:
     - Remove `"--repo"` from the `refused` of `("pr", "create")`, which then keeps only `["--head"]`, and of `("issue", "create")`, which then refuses nothing.
     - In `_check_create`, after the existing checks for `gh pr create`, call `_check_repo` when `invocation.repo is not None`. That includes the empty string, which the form check rejects.
     - `_check_repo`:
       - Rejects a value whose form is not allowed (see Decisions) before any gh call. The match is anchored on the whole value; a pattern ending in `$` also matches before a trailing newline.
       - Runs `gh repo view --json url` and `gh repo view <value> --json url` concurrently through `_gh` under one `GH_BUDGET` deadline.
       - Evaluates the current repository's result first, then the target's, applying the URL checks and reasons from Decisions. When both lookups fail, the reason is the current repository's.
     - For `gh pr create`, the upstream reasons take precedence: a bad `--repo` on an unpushed branch reports the upstream reason.
   - Reference: `_check_author` for the parallel lookups and JSON parsing; `GITHUB_REPO` for the owner and repository character class.
   - Check: the tests in the next step.

4. **Pin the new behavior in tests and move the old expectations**
   - Target: `tests/test_github.py`
   - Change:
     - Remove `"gh issue create -R o/r -t x"` and `"gh issue create --repo=o/r -t x"` from `test_forms_that_are_never_exempted_query_nothing`, and `"gh pr create -R o/r"` from `test_pr_create_that_may_push`.
     - Add to `CreateTest` (or a new `RepoFlagTest(GithubTestCase)`):
       - **Exempted forms.** For both `gh issue create -t x --repo <v>` and `gh pr create --fill -R <v>`, these values are exempt: `o/r`, `O/R`, `github.com/o/r`, `GitHub.com/o/r`, `https://github.com/o/r`, `https://github.com/o/r.git`, `https://github.com/o/r/`, `git@github.com:o/r.git`. Each makes exactly the two `repo view` calls, one with the value as given.
       - **Another repository.** The target URL `https://github.com/o/other` asks with the mismatch reason.
       - **Forms rejected without a lookup.** These ask with `stub.calls == []`: `""`, `-x/y`, `ghe.example.com/o/r`, `https://ghe.example.com/o/r`, `https://github.com@evil.example/o/r`, `https://github.com.evil.example/o/r`, `http://github.com/o/r`, `https://github.com:443/o/r`, `o/r/x`.
       - **Lookup failures.** `fail=OSError`, `fail=TimeoutExpired`, `returncode=1`, and `GH_BUDGET` patched to 0 each ask with the existing `_gh` reasons (`cannot run gh`, the too-slow reason, `gh repo view failed: …`). A current or target URL on another host asks with the matching reason. A target that fails while the current one succeeds also asks.
       - **Repeated `--repo`.** `gh issue create -R o/r --repo o/r -t x` asks without a call.
       - **Branch not pushed.** `gh pr create -R o/r` on `main` (no upstream) asks with the upstream reason and makes no gh call.
     - Add to `EvaluateTest`:
       - With the option on, `gh issue create --repo o/r -t x` and `gh pr create --repo o/r --fill` are allowed.
       - A mismatch ends with `[trust_own_issues_and_prs: --repo names …]`.
       - In `test_option_off_changes_nothing`, add `gh pr create -R o/r --fill` and `gh issue create --repo o/r -t x`. They keep their unchanged reason and make no call.
   - Check: `python3 -m unittest -v` in `plugins/agent-guard/tests` passes. Every test that is not in the moved list passes without edits.

5. **Bring the rationale text in line**
   - Target: the docstring and `GH_BUDGET` comment in `github.py`; `README.md`
   - Change:
     - Docstring "Creation" bullet: describe the new rule (no `--repo`, or a `--repo` naming the repository `gh repo view` returns; never with `GH_REPO` set).
     - `GH_BUDGET` comment: its claim that the git and gh budgets "never add up" is false for `gh pr create --repo`, where the git checks (2 calls × 3 seconds) run before the gh lookups (4 seconds + 1 for cleanup). Say that they run in series and stay under the 15-second hook timeout.
     - README "Trusting your own issues and PRs": the exempted list gains creation with a `--repo` naming the current repository, with the accepted forms. The asking list no longer says that creation with `--repo` always asks; instead it lists `--repo` naming another repository, another host or an unlisted form, a current repository that cannot be looked up, and any creation while `GH_REPO` is set. The existing combined bullet with `-H` and the upstream conditions has to be split, not just edited.
     - README Limitations: the "current repository is the one gh picks" bullet also applies to `--repo` (in a fork clone whose default is the parent, `--repo <parent>` passes); the `gh` dependency bullet says creation with `--repo` costs two lookups too; the `GH_REPO` / `GH_HOST` note covers creation (`GH_REPO` visible to the hook makes creation ask; `GH_HOST` set only for the Bash tool can still send a host-less `OWNER/REPO` elsewhere).
   - Check: no sentence in README or the docstring still says that creation with `--repo` always asks.

6. **Check the real hook end to end**
   - Change: none. Verification only.
   - Check: from the worktree root, pipe `{"tool_name":"Bash","cwd":"<worktree>","tool_input":{"command":"<command>"}}` into `sh plugins/agent-guard/hooks/guard.sh`. Use `CLAUDE_PLUGIN_OPTION_TRUST_OWN_ISSUES_AND_PRS=true` and the real gh. Run it outside the sandbox, because gh needs TLS. This only asks the hook; nothing is created.
     - `gh issue create --repo mach3/claude-plugins -t x` prints nothing (allow). So do `--repo https://github.com/mach3/claude-plugins.git`, `--repo https://github.com/mach3/claude-plugins/` and `--repo git@github.com:mach3/claude-plugins.git` (the planner confirmed with gh 2.106.1 that `gh repo view` resolves all of them).
     - `gh pr create --repo mach3/claude-plugins --fill`: if the current branch has an upstream on origin with the same name and `HEAD` equals it, it prints nothing; otherwise it prints the matching upstream ask. Either outcome is correct; report which one was seen.
     - With `--repo cli/cli` it prints an ask whose reason contains `--repo names https://github.com/cli/cli`.
     - With `GH_REPO=cli/cli` in the hook's environment, it prints the `GH_REPO` ask.

     The issue's real `gh pr create --repo mach3/claude-plugins` is not run during implementation. It is checked when this issue's PR is opened, as the issue's Verification states.

### Tests and verification

- [ ] `StubGh` answers `gh repo view` with or without a value. `helpers.py` clears `GH_REPO` / `GH_HOST`.
- [ ] With `GH_REPO` set, every creation, with or without `--repo`, asks before any git or gh call.
- [ ] Each allowed value form is exempt for both kinds, and exactly two `repo view` calls are made.
- [ ] Other repositories, other hosts, unlisted forms, a repeated `--repo`, lookup failure, timeout and an exhausted budget ask with the stated reason. The forms rejected locally make no call.
- [ ] `gh pr create --repo` on an unpushed branch asks without a gh call.
- [ ] With the option off, `--repo` creation keeps its reason and makes no call.
- [ ] `cd plugins/agent-guard/tests && python3 -m unittest -v`
- [ ] The end-to-end check in step 6 shows allow for each listed `--repo` form, the outcome for `gh pr create --repo`, the mismatch ask, and the `GH_REPO` ask.

### Risks and mitigations

- **A permissive form check would send lookups to other hosts.** `startswith` or an unanchored regex would let `https://github.com@evil.example/...` and `https://github.com.evil.example/...` reach gh, which would query that host. The decision would still be ask, but the "never query another host" rule would break. Use `re.fullmatch` with a literal host. The step-4 tests pin these values with `stub.calls == []`.
- **The stub could hide a broken comparison.** If `StubGh` answered every `repo view` with the same URL, a comparison that always succeeds would pass. The "another repository" test must return a different target URL.
- **`GH_HOST` set only for the Bash tool** can still make a host-less `OWNER/REPO` mean another host for the real command. This is accepted and documented in README Limitations, like the existing note for edits.
- **Rollback.** Revert the commit. There is no data, configuration or migration to undo.
<!-- implementation-plan:end -->
