# Security review policy for claude-plugins

Each section below applies only to changes under the path in its heading.

## plugins/agent-guard/

agent-guard is a PreToolUse hook that checks the Bash commands an AI agent runs and returns deny / ask.

- Its purpose is to stop an agent's accidental mistakes. It is not a security boundary against someone who deliberately evades it. Do not report command forms that an agent would not plausibly write in normal work and that exist only to get around the guard.
- The items listed under "Limitations" in `plugins/agent-guard/README.md` are accepted on purpose. Do not report them.
- Do report:
  1. Commands an agent would write in normal work that should be deny / ask but pass.
  2. Errors, timeouts or configuration mistakes that fail open (let the command through) instead of asking.
  3. Vulnerabilities in the hook itself, such as executing the command it analyses.
- When proposing a change to a decision, also consider whether it would wrongly block everyday commands.
