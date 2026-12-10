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
| [flow](plugins/flow) | Skills for the everyday development flow: commit the working tree split by concern |
| [worktree](plugins/worktree) | Set up a Git worktree for a task, with its local files and its own port, and start Claude in it |

## Layout

```
.claude-plugin/marketplace.json   # marketplace definition
plugins/<name>/                   # one directory per plugin, each with its own LICENSE
```

## License

See the LICENSE in each plugin's directory. The repository itself is MIT.
