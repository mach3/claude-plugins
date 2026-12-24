# Judging

How `/harness-keeper:inspect` and `/harness-keeper:audit` judge the units that `inspection.py prepare` wrote. Run the commands exactly as your skill's SKILL.md writes them; this file holds none.

## Judge

Read every `prompt` file of the `units` that `inspection.py prepare` printed. Then launch one Agent call per unit, all in one message, in the foreground (`run_in_background: false`): `subagent_type` `harness-keeper:inspector`, and the prompt file's whole text as the prompt. Add nothing to it; the judges must not learn what you expect.

For each reply, take its fenced `json` block and write it with the Write tool to that unit's `result` path, unchanged: do not fix, reformat or summarize it. When a reply has no JSON block, write nothing for that unit.

## Check

Run your skill's check command on the `run` that `inspection.py prepare` printed. It prints each unit's `status` and `problems`. For each unit with `problems` or `missing`, launch one new inspector, once, with the unit's prompt followed by a section `## Your previous reply` holding the reply (when there was one) and `## Problems to fix` listing the problems, and write its JSON block to the same `result` path. Launch all of these in one message. Do not send a unit back a second time: what still fails is dropped when the run is finished.
