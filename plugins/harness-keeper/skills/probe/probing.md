# Probing

How `/harness-keeper:probe` and `/harness-keeper:audit` run the probers that `probe.py` asks for. Run the command exactly as your skill's SKILL.md writes it; this file holds none.

Repeat until the next command prints an empty `units` list:

1. Run your skill's next command on the `run` that `probe.py prepare` printed. It prints `{"units": [{"unit", "prompt", "result"}]}`.
2. Launch one Agent call per unit, all in one message, in the foreground (`run_in_background: false`): `subagent_type` `harness-keeper:prober`, and as the prompt only this sentence, with the unit's `prompt` path: `Carry out the task in the file <prompt>.` Add nothing to it, and do not paste the file: the probers must not learn what you expect or that others answer too.
3. For each reply, take its fenced `json` block and write it with the Write tool to that unit's `result` path, unchanged: do not fix, reformat or summarize it. When a reply has no JSON block, or the agent failed or could not read its files, write `{}`.

Write a result for every unit before you run the next command: a unit without one is asked for again. The script itself sends a reply with problems back once, as a unit of its own, so never relaunch a prober yourself.
