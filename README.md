# claude-plugins

A Claude Code plugin marketplace (`mach3`) by mach3.

```sh
claude plugin marketplace add mach3/claude-plugins
claude plugin install <plugin>@mach3
```

## Plugins

| Plugin | Description |
|---|---|
| [agent-guard](plugins/agent-guard) | A PreToolUse hook that denies or asks about dangerous Bash commands an AI agent runs |
| [flow](plugins/flow) | Skills for the everyday development flow: issue, plan, build, polish, pr, revise and gate (carry an issue through to a mergeable pull request), next (show where the work stands and what to run next), commit (split by concern), principles, redteam and review (review against engineering principles, adversarially, or as a reader of a pull request), and test-essentials, test-optimize and comment-optimize (tune tests and comments) |
| [harness-keeper](plugins/harness-keeper) | Skills that keep a project's Claude Code harness (CLAUDE.md, skills, settings, hooks, MCP) lean and correct: lint, inspect, probe and audit, with a shared report, and apply, which fixes the approved findings |
| [house-keeper](plugins/house-keeper) | Skills for the periodic upkeep of a project: deps-audit (resolve vulnerable dependencies by risk) and deps-outdated (update outdated dependencies in verified batches), for pnpm, npm and yarn, actions-outdated (update the GitHub Actions a repository uses, and report retired runner labels), and dead-code (remove unused files, exports and dependencies found by knip in verified batches) |
| [spec-from-code](plugins/spec-from-code) | Skills that recover specifications from existing code: map (list the features with their entry points and a suggested order), clarify (write the specification of one feature, keep facts, guesses and unknowns apart, and record what people decide about it) and sync (bring the specifications up to date with later code changes) |
| [worktree](plugins/worktree) | Skills for working in git worktrees |

## Layout

```
.claude-plugin/marketplace.json   # marketplace definition
plugins/<name>/                   # one directory per plugin, each with its own LICENSE
```

## License

See the LICENSE in each plugin's directory. The repository itself is MIT.
