---
name: probe
description: Test whether the project's Claude Code skills can be read in more than one way. Three independent read-only subagents say what they would do under a skill in the same situations, and one report names the lines they took differently, had to fill in themselves (ambiguity), or that leave the skill's limits unclear (boundary). Use when the user says "/harness-keeper:probe", "is this skill ambiguous", "probe the deploy skill" or "would another agent read this skill the same way"; do not use to apply the fixes, to judge a skill by reading alone (use inspect), or for CLAUDE.md, commands and agents.
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/probe.py:*), Read, Write
---

# Probe

Have one subagent write situations for each skill, three others say independently what they would do in them, and one compare the answers. This skill changes nothing in the harness: the probers can only read, and the only files you write are the reply files under the run directory.

Run each `python3` command in this skill exactly as written, as a Bash call of its own, with no variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a permission prompt in later turns.

## 1. Prepare

Pass the session's scratchpad directory as an absolute path, then the skills the user named, if any, each as its directory name or path:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/probe.py prepare <scratchpad> <skill>...
```

Without names it takes the skills with uncommitted changes first, then the most recently committed, up to 10. It prints `{"run", "skills", "unprobed"}`. On exit 2, report stderr as the cause and stop.

## 2. Probe

Read `${CLAUDE_PLUGIN_ROOT}/skills/probe/probing.md` and follow it. Its next command is:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/probe.py next <run>
```

On exit 2, report stderr as the cause and stop.

## 3. Finish

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/probe.py finish <run>
```

It writes one report and prints `{"json", "markdown", "counts", "dropped", "unprobed", "changed_files"}`.

- **Exit 0 or 1**: the report was written. Go on.
- **Exit 2**: no report was written. Report stderr as the cause and stop. Do not read an older report in its place.

## 4. Summarize

Read the Markdown report at the `markdown` path. Report in this order:

1. Every finding: its check, title, location and suggestion, with the scenario and what the readers would do in it. When their answers agree, name the point they each had to fill in.
2. The skills with no ambiguity found, with the number of scenarios. Say once that this is not proof that a skill is clear: the readers are the same model and can misread a line the same way.
3. The points that were dismissed, in one line each with the reason, the scenarios that were not judged, and, for every skill beside which the report says so, the number of assumptions left out: points a reader reported filling in without an exact quote of the skill's line, or incompletely, so the comparer did not see them. The number adds up the three readers, so several can be about the same point.
4. The skills not probed (`unprobed`), each with its reason, and the checks that were `skipped`, so that a skill nobody probed is never read as "no problems".
5. `dropped`: how many findings were thrown away because their quotes did not match the skill, repeated another finding, broke the format, or were about a skill that changed.
6. The path of the report, and the stderr line suggesting a `.gitignore` entry when the script printed one.

Do not fix anything, and do not propose edits beyond each finding's suggestion. Fixing is the user's decision, and `/harness-keeper:apply` does it.
