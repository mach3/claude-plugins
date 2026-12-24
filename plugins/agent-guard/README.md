# agent-guard

A plugin that checks the Bash commands an AI agent (Claude Code) runs, before they run, through a PreToolUse hook. Dangerous operations are **denied**, and operations that need confirmation are sent to an **ask** prompt.

It exists to stop an agent's accidental mistakes. It is not a security boundary (see [Limitations](#limitations)).

## Policy

Operations are sorted by whether they can be undone and whether other people can see them.

| Decision | Covers |
|---|---|
| let through | local commits, pushes to working branches, read-only commands, operations on local development data |
| ask | creating, editing or commenting on PRs and issues, destructive infrastructure operations, production deploys, publishing packages, sudo, forms that cannot be judged |
| deny | pushes to the default branch, force pushes, deleting remote branches, merging PRs, broad recursive deletes, formatting disks, power operations |

- **git push uses an allowlist.** Only forms known to be safe pass. Forms that cannot be judged (unknown options, aliases, config overrides, dynamically built commands, ...) ask. Ref names are resolved by git itself (`git rev-parse`)
- **Declarative rules match the token list after quotes and wrappers are removed.** The same check applies to `git pu"sh"`; commands run through `env` / `command` / `sudo` / `timeout`; `bash -c "..."`; `eval`; command substitution; piping into a shell; heredocs; package runners such as `npx` / `pnpm exec`; the bodies of `if` / `for` / `while`; tools that inject environment variables such as `op run --` / `doppler run --` / `direnv exec`; `find -exec` / `xargs`; and the commands inside `git submodule foreach` / `git rebase --exec`
- **Commands that git or environment variables run are checked too.** The values of `GIT_PAGER` / `GIT_EDITOR` / `GIT_SSH_COMMAND` and similar, and of `git -c core.pager=...` / `credential.helper=...` and similar, are checked as commands themselves. `git -c` lets through only keys known to be harmless (`commit.gpgsign`, `color.*`, ...) and asks about anything else
- **Fail closed.** Errors during the check, a missing python3 and a broken extra rules file all result in ask
- When several decisions come out, the stronger one wins (deny > ask)

## Requirements

- macOS or Linux (on Windows, use it inside WSL; native Windows is not supported)
- python3 (3.9 or later). Only the standard library is used. On macOS it comes with the Xcode Command Line Tools

## Installation

```sh
claude plugin marketplace add mach3/claude-plugins
claude plugin install agent-guard@mach3
```

To use it as a team, add this to the project's `.claude/settings.json`:

```json
{
  "extraKnownMarketplaces": {
    "mach3": { "source": { "source": "github", "repo": "mach3/claude-plugins" } }
  },
  "enabledPlugins": { "agent-guard@mach3": true }
}
```

Each member runs `claude plugin install agent-guard@mach3 --scope project` once per clone.

### Updating

Auto-update is off by default for third-party marketplaces. To update by hand, run `claude plugin update agent-guard@mach3`, then run `/reload-plugins` or start a new session. To update automatically, open `/plugin`, go to the **Marketplaces** tab, select `mach3` and turn auto-update on.

## Configuration (userConfig)

| Key | Description | Example |
|---|---|---|
| `protected_branches` | Extra branches to protect from pushes. main, master and the branch origin/HEAD points to are always protected | `develop,release` |
| `disabled_categories` | Categories to skip. The git push check cannot be disabled | `deploy,docker` |
| `extra_rules` | Path to a JSON file with your own rules | `~/.config/agent-guard/rules.json` |
| `trust_own_issues_and_prs` | Off by default. When on, creating issues and PRs in the current repository, editing your own on github.com, and commenting on your own in the current repository run without confirmation. See [Trusting your own issues and PRs](#trusting-your-own-issues-and-prs) | `true` |
| `sandbox_excluded_commands` | Off when empty. Commands that have to run outside Claude Code's sandbox. Calls written so that they stay inside it are denied. See [Calls that stay inside the sandbox](#calls-that-stay-inside-the-sandbox) | `gh,playwright-cli` |

### Categories

| Category | Main targets | Decision |
|---|---|---|
| `git` | `reset --hard`, `branch -D`, `clean -f`, `tag -d`, `stash clear`, `checkout .` / `restore .` that discard changes across the whole working tree (named files and `restore --staged` are not covered) | ask |
| `github` | `gh pr create/comment/review/edit/close`, `gh issue create/comment/edit/close`, `gh api` with a write method, GraphQL mutations, `gh secret set` | ask |
| | `gh pr merge`, `gh repo delete`, merging PRs through the API, GraphQL mutations that merge or delete | deny |
| `filesystem` | `rm -r` and `find -delete` whose target is `/`, a top-level directory, home or its children, or the working directory or its ancestors | deny |
| | `rm -r` whose target comes from a variable or command substitution, `xargs rm -r`, and `rm -r` where the working directory cannot be tracked (after `pushd`, ...) | ask |
| `system` | `sudo`, `doas`, `killall`, `pkill`, `chown -R`, `chmod -R 777`, `launchctl unload`, `crontab -r` | ask |
| | `mkfs`, `diskutil erase*`, `dd` to a device, `shutdown`, `reboot` | deny |
| `cloudflare` | `wrangler` delete / purge commands, destructive SQL against a remote D1 database, `d1 migrations apply`. Not covered when `--local` is given | ask |
| `kubernetes` | `kubectl delete/drain`, `replace --force`, `apply --prune`, `helm uninstall` | ask |
| `terraform` | `destroy`, `apply`, `state rm/push/mv` and `force-unlock` of `terraform` / `tofu` / `terragrunt` | ask |
| `aws` | subcommands such as `delete-*` / `terminate-*`, `s3 rm --recursive`, `s3 rb`, `s3 sync --delete` | ask |
| `gcp` | `gcloud ... delete`, `gcloud storage rm -r`, `gsutil rm -r`, `gsutil rb` | ask |
| `database` | DROP, TRUNCATE, and DELETE / UPDATE without WHERE passed to `psql` / `mysql` with `-c` / `-e`; `dropdb`; `prisma migrate reset`; `supabase db reset --linked`; `rails db:drop`; `redis-cli FLUSHALL` | ask |
| `docker` | `system prune -a`, `volume rm/prune`, `compose down -v` | ask |
| `paas` | `vercel rm`, `firebase firestore:delete`, `supabase ... delete`, `fly ... destroy`, `heroku apps:destroy` | ask |
| `deploy` | `wrangler deploy`, `vercel --prod`, `netlify deploy --prod`, `firebase deploy`, `fly deploy`, `gcloud run deploy`, `kubectl apply`, `helm upgrade`, `supabase db push`, `prisma migrate deploy` | ask |
| `publish` | `publish` of `npm` / `pnpm` / `yarn` / `cargo` / `uv`, `gem push`, `twine upload` | ask |
| `sandbox` | calls that keep a command named in `sandbox_excluded_commands` inside the sandbox. Only with that option set | deny |

All rules are in [`hooks/agent_guard/catalog.py`](hooks/agent_guard/catalog.py). The id of the matching rule is shown at the end of the decision reason.

### Extra rules

Write an array of rules in the JSON file named by `extra_rules`. Extra rules can only make the checks stricter; they cannot relax the built-in rules.

```json
[
  {
    "id": "team.deploy-prod",
    "category": "team",
    "decision": "ask",
    "command": "make",
    "args": ["deploy-prod"],
    "reason": "production deploys need confirmation"
  },
  {
    "id": "team.ansible-limit",
    "decision": "deny",
    "command": ["ansible-playbook"],
    "flags": [["--limit", "-l"]],
    "not_flags": ["--check"],
    "reason": "running ansible against production is not allowed"
  }
]
```

| Field | Required | Description |
|---|---|---|
| `id` | yes | Identifier shown in the decision reason |
| `decision` | yes | `ask` or `deny` |
| `command` | yes | Command name. A string or an array. Globs are allowed (`mkfs.*`) |
| `reason` | yes | Explanation shown on the confirmation prompt or as the deny reason |
| `category` | | The unit `disabled_categories` turns off. Defaults to `custom` |
| `args` | | Patterns that must appear, in this order, among the positional arguments. They need not be adjacent. Matched as globs; `\|` separates alternatives. Write a literal `*` as `[*]` |
| `flags` | | Option conditions. An array of arrays: the inner arrays are "any of", the outer is "all of". `-f` also matches clusters such as `-rf`. Writing `--method=POST\|DELETE` matches the value too |
| `not_flags` | | Options that stop the rule from matching when any of them is present |
| `not_args` | | Patterns that stop the whole rule from matching when any positional argument matches |
| `predicate` | | Matches only when the arguments contain one of: `sql` (destructive SQL), `mongo` (a destructive MongoDB operation), `graphql_mutation` (a GraphQL mutation), `graphql_irreversible` (a mutation that merges or deletes) |

If the file cannot be read or is malformed, every Bash command asks.

### Trusting your own issues and PRs

When an agent already shows you the exact text and asks before it creates, edits or comments on an issue or PR, the hook's prompt asks a second time. With `trust_own_issues_and_prs` on, these commands run without the hook asking:

- `gh pr create` and `gh issue create` in the current repository: without `-R` / `--repo`, or with a `-R` / `--repo` that names the same repository. For the comparison the hook runs `gh repo view --json url` (the repository `gh` picks) and `gh repo view <value> --json url` (the one the value names), and compares the two URLs without regard to case. The value must be written as `OWNER/REPO`, `github.com/OWNER/REPO`, `https://github.com/OWNER/REPO` (with or without `.git` and a trailing `/`) or `git@github.com:OWNER/REPO` (with or without `.git`). `gh pr create` also needs the current branch to be pushed: its upstream must be the same branch on a remote, and `HEAD` must equal it, because otherwise `gh pr create` may push the branch itself
- `gh pr edit|ready|close|reopen` and `gh issue edit|close|reopen` on an issue or PR that you authored on github.com. The hook runs `gh <pr|issue> view <target> --json author,url` with the same target and `--repo` as the command (for a PR with no target, the current branch's PR), and compares the author with `gh api --hostname github.com user`
- `gh pr comment` and `gh issue comment`, and `close` / `reopen` with `-c` / `--comment`, on an issue or PR that you authored in the current repository. The author is checked as above, and a third lookup, `gh repo view --json url` (the repository `gh` picks), must name the repository in the item's URL, compared without regard to case

Everything else keeps asking, with the reason in the prompt:

- `gh pr review`, which bears on merging
- `gh pr lock|unlock` and `gh issue lock|unlock|delete|transfer|pin|unpin`
- comments, and `close` / `reopen` with `-c` / `--comment`, on your own issue or PR in another repository
- comments with `--delete-last`, which cannot be undone, or with `-e` / `--editor` or `-w` / `--web`, which write the text where it cannot be shown first (`=false` is fine)
- `gh pr close` with `-d` / `--delete-branch` (`--delete-branch=false` is fine)
- any `gh pr create` / `gh issue create` while `GH_REPO` is set in the hook's environment, with or without `-R` / `--repo`, because `gh` then creates in `GH_REPO`, which `gh repo view` does not follow
- creation whose `-R` / `--repo` names another repository, a host other than github.com, or a form not listed above, and creation with `-R` / `--repo` when either repository cannot be looked up (`gh` missing or not signed in, no remote, no network, a lookup that times out). Values in other forms or naming another host are never looked up; a value without a host is looked up on the host `gh` defaults to
- `gh pr create` with `-H` / `--head`, and `gh pr create` on a branch with no upstream, a local upstream, an upstream of another name, or one that differs from it
- anything other than a single plain `gh pr …` / `gh issue …` command: `gh` combined with other commands, prefix variables (`GH_REPO=… gh …`), wrappers, a path to `gh`, a global flag before `pr` / `issue` (`gh -R o/r pr edit …`), any `$` or backtick in the command, a redirection target or a heredoc body whose delimiter is not quoted, and any unquoted `{`, `*`, `?` or `[` (brace expansion and globs). So `--body "$(cat …)"` asks; write the body with `--body-file -` and a heredoc with a quoted delimiter (`<<'EOF'`), whose body may contain anything. Where [`sandbox_excluded_commands`](#calls-that-stay-inside-the-sandbox) applies, the heredoc is denied; write the body to a file and use `--body-file <path>`
- flags the hook does not know for that subcommand (the list follows gh 2.106.1), short flags in a cluster or with an attached value (`-tTitle`), `--`, `-R` / `--repo` given more than once, and more than one target (`gh issue edit 1 2`)
- any case where the author cannot be determined: `gh` missing or not signed in, no network, a lookup that times out, a target URL or `--repo` on a host other than github.com, or an item that is not on github.com

`gh pr merge` stays denied, and `gh api`, `gh repo`, `gh release` and `gh secret` are unchanged. With the option off, every decision and reason is the same as without it. If the value is not recognized as on or off, the option stays off and the prompt says so.

### Calls that stay inside the sandbox

Claude Code's `sandbox.excludedCommands` takes a Bash call out of the sandbox only when it covers every command in the call, and some forms keep the call inside even then. `gh pr list | jq .` therefore runs inside the sandbox and fails with an error such as `x509: OSStatus -26276`, which an agent easily mistakes for a bug in the code. With `sandbox_excluded_commands` set to `gh,playwright-cli`, such a call is denied before it runs, and the reason says how to rewrite it.

The check acts on a call that runs one of the listed commands when the settings files turn the sandbox on (`sandbox.enabled`) and their `excludedCommands` covers that command. In other projects nothing changes. These forms were measured on Claude Code 2.1.357 (macOS):

| Denied | Rewrite |
|---|---|
| `gh api … > f`, `2>/dev/null`, `< f`, `<<<`, a heredoc (`2>&1` and `>&2` are fine) | read the output from the tool result; `--body-file <path>` for a body; `--filename=<path>` for `playwright-cli screenshot`, `pdf`, `snapshot` and `eval`; `curl -o <file> -H "Authorization: Bearer $(gh auth token)" …` to save an API response |
| a command that `excludedCommands` does not cover, before or after (`gh … \| jq .`, `gh … && echo done`, `X=1; gh …`) | `--jq` or `--template`; a Bash call of its own |
| `cd dir && gh …` | `-R OWNER/REPO` |
| a backtick or `$(` anywhere in the call, also inside single quotes or in a comment; `<(…)`, `$'…'` or `$"…"` | put the text in a file and pass the file |
| `( gh … )`, `{ gh …; }`, `if` / `for` / `while` | one Bash call per command |
| `command gh …`, `/path/to/gh …` without an entry for that path | the bare name |

Not denied: a listed command that appears only inside a command substitution (`curl -H "… $(gh auth token)"`), `gh auth token` itself, which works inside the sandbox, and a call with `dangerouslyDisableSandbox` where `sandbox.allowUnsandboxedCommands` permits it. Operators inside a parameter expansion (`${url%%&*}`) do not keep a call inside the sandbox either. A call this check cannot read is let through, and so is one with an array literal, a glob group such as `!(a|b)`, a function definition, a `case` or an unclosed `[[`.

## Limitations

- **It is not a security boundary.** The hook runs with the user's privileges and stops when the plugin is disabled or `disableAllHooks` is set. It cannot stop someone who deliberately evades it. To protect the default branch reliably, also use GitHub branch protection
- **It does not look inside scripts.** Commands run inside `./release.sh`, `npm run deploy`, a Makefile, a `python -c` subprocess and the like are not caught
- **SQL passed by file or stdin is not checked.** `psql -f x.sql`, `psql < x.sql` and `wrangler d1 execute --file` pass (so migrations don't prompt every time)
- **`gh api` is judged by the form of its arguments.** Write methods (`-X POST` and the like, and the implicit POST of `-f` / `-F` / `--input`) and GraphQL mutations ask; mutations that merge PRs or delete repositories or branches are denied. A query read from a file (`-F query=@file.graphql`) is not inspected
- **Rules look for positional arguments in order.** When a resource name is spelled like a subcommand, as in `kubectl get pod delete`, the command may ask (a false positive on the safe side)
- **The default branch is found through `origin/HEAD`.** Without `origin/HEAD`, as in a repository made with `git init` and `git remote add`, a default branch other than main / master and `protected_branches` (develop, for example) is not protected. Set it with `git remote set-head origin --auto`
- When the hook times out (15 seconds), Claude Code runs the command. To avoid that, git queries stop after 3 seconds each and 8 seconds in total, and stopping results in ask. Commands longer than 100 KB ask without being analysed
- `git subtree push` and `git send-pack`, which push without git push, ask without analysing where they push to
- **"The current repository" is the one `gh` picks.** That is the repository set with `gh repo set-default`, or otherwise one chosen from the git remotes. In a fork clone where that is the parent repository, `gh issue create` / `gh pr create` without `-R`, or with `-R` naming the parent, post there without asking, and comments on your own items in the parent repository are posted without asking too. Point the default at your fork, or leave the option off in such clones
- **`trust_own_issues_and_prs` depends on `gh`.** `gh` must be on the hook's `PATH` and signed in to github.com. Each edit it exempts, and each creation with `-R` / `--repo`, costs two lookups on GitHub, and each comment three, run at the same time. `gh pr create --repo` runs them after its git checks. Each stops after 4 seconds (plus up to 1 second to clean up), and stopping results in ask. GitHub Enterprise is not supported. `GH_REPO` in the hook's environment makes every creation ask. If a shell profile sets `GH_REPO` or `GH_HOST` only for the Bash tool, the hook does not see them and may look up a different repository than the one the command edits, comments on or creates in (with `GH_HOST`, `-R OWNER/REPO` without a host means a repository on that host), so don't set them that way while the option is on
- **`sandbox_excluded_commands` reads settings files only.** Managed settings and `--settings` are not read: a sandbox they turn on is missed, and one they turn off, or one that cannot start on the machine, still counts as on. The files are read for the directory the session started in, so `/cd` is not followed. Commands started by `xargs`, `find -exec` or `bash -c` are not looked into. A later version of Claude Code may let more forms leave the sandbox; empty the option, or add `sandbox` to `disabled_categories`, if calls are denied needlessly

## Development

```sh
cd plugins/agent-guard/tests
python3 -m unittest -v
```

Tests that depend on git state clone this repository into a temporary directory. To run them before there are any commits, set `AGENT_GUARD_TEST_SOURCE` to the path of another repository.

`plugin.json` has no `version` on purpose. Claude Code then uses the commit of the plugin's directory as its version, so every change merged into `main` reaches users on their next update. With a fixed `version`, users keep their cached copy until the string changes.

## License

MIT
