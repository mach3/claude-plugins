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

## Limitations

- **It is not a security boundary.** The hook runs with the user's privileges and stops when the plugin is disabled or `disableAllHooks` is set. It cannot stop someone who deliberately evades it. To protect the default branch reliably, also use GitHub branch protection
- **It does not look inside scripts.** Commands run inside `./release.sh`, `npm run deploy`, a Makefile, a `python -c` subprocess and the like are not caught
- **SQL passed by file or stdin is not checked.** `psql -f x.sql`, `psql < x.sql` and `wrangler d1 execute --file` pass (so migrations don't prompt every time)
- **`gh api` is judged by the form of its arguments.** Write methods (`-X POST` and the like, and the implicit POST of `-f` / `-F` / `--input`) and GraphQL mutations ask; mutations that merge PRs or delete repositories or branches are denied. A query read from a file (`-F query=@file.graphql`) is not inspected
- **Rules look for positional arguments in order.** When a resource name is spelled like a subcommand, as in `kubectl get pod delete`, the command may ask (a false positive on the safe side)
- **The default branch is found through `origin/HEAD`.** Without `origin/HEAD`, as in a repository made with `git init` and `git remote add`, a default branch other than main / master and `protected_branches` (develop, for example) is not protected. Set it with `git remote set-head origin --auto`
- When the hook times out (15 seconds), Claude Code runs the command. To avoid that, git queries stop after 3 seconds each and 8 seconds in total, and stopping results in ask. Commands longer than 100 KB ask without being analysed
- `git subtree push` and `git send-pack`, which push without git push, ask without analysing where they push to

## Development

```sh
cd plugins/agent-guard/tests
python3 -m unittest -v
```

Tests that depend on git state clone this repository into a temporary directory. To run them before there are any commits, set `AGENT_GUARD_TEST_SOURCE` to the path of another repository.

`plugin.json` has no `version` on purpose. Claude Code then uses the commit of the plugin's directory as its version, so every change merged into `main` reaches users on their next update. With a fixed `version`, users keep their cached copy until the string changes.

## License

MIT
