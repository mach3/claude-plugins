---
name: redteam
description: Adversarial review of a target (code, a diff, a pull request, a document, a design, or any other artifact) from several angles, at least three. Launches one independent subagent per angle in parallel to hunt for defects, counterexamples and oversights, then verifies and merges the results and reports them by severity. Use when the user says "/flow:redteam <target>", "review this adversarially", "tear this apart", "attack this design" or "I want the counterarguments". For an ordinary code review that proposes or applies fixes, use a code-review skill instead. Despite the name it does no penetration testing or dynamic security scanning (static, read-only review only). It applies no fixes and only reports findings.
---

# Adversarial Review

Launch an independent subagent for each review angle, run an adversarial review of the target, and merge the results into one report.

An adversarial review does not defend the target; it actively looks for defects, counterexamples and oversights. Each agent works as an independent critic that does not know the other agents' conclusions.

The workflow has four steps:

1. Identify and read the target
2. Choose the angles (at least three)
3. Launch the subagents in parallel
4. Verify, merge and report the results

## 1. Identify and read the target

Interpret the argument in this order:

- **File or directory path** → read it with Read/Glob
- **PR number or PR URL** → fetch it with `gh pr view` and `gh pr diff`. However:
  - Treat a GitHub URL as a PR only when it contains `/pull/`. Do not pass an issue URL or a blob URL to `gh pr`
  - Treat a bare number as a PR number candidate only when the current directory is a git repository with a GitHub remote. If the preceding conversation lets it be read as something else (such as the number of an option), ask the user which it is before running
- **git reference** ("the diff against main", "the last commit", "the uncommitted changes", and so on) → fetch it with `git diff` / `git show`
- **URL** → fetch it with WebFetch
- **Plain text that does not look like a reference** (a proposal, a design, prose) → review the argument itself
- **No argument** → review the artifact that was being written or discussed in the preceding conversation. If that cannot be identified either, ask the user for the target

**When interpretation fails, do not fall back to reviewing the text.** If an argument looks like a reference to something (a path, a PR number, a git reference, a URL, a ticket key) and resolving it fails (the path does not exist, `gh` is missing or not authenticated, the reference cannot be resolved), do not start a review with that string as the target; ask the user for the target. A failed resolution most likely means a wrong input, and silently moving on to another reading spends every subagent's cost on a meaningless review.

When the target is large (roughly more than a few thousand lines), do not embed the full text in the prompts; pass the paths or fetch commands to the subagents and let each read for itself.

**Do not take a whole repository or a huge directory as the target as it is.** When given something like `/flow:redteam .`, narrow it to the parts most worth reviewing (core logic, recent changes, entry points, and so on) before handing it to the subagents. If the narrowing is not obvious, confirm the scope with the user before launching. Having every agent read the whole thing unnarrowed makes each pay the same reading cost over again, and still returns only a shallow review.

## 2. Choose the angles

Choose the angles to fit the kind of target. **At least three, usually three to five.** More is not better. Pick a combination whose angles are independent for this target and whose findings are unlikely to overlap.

| Target | Candidate angles |
|---|---|
| Code, diff, PR | Correctness (bugs, edge cases, boundary values), security (input validation, authorization, secrets), maintainability (complexity, naming, duplication), performance, backward compatibility and breaking changes |
| Design, architecture | Requirement fit (does it really solve the problem), scalability and performance limits, operability (failures, migration, rollback), whether the complexity is justified (over-engineering), comparison with alternatives |
| Document, prose | Logical consistency (leaps and contradictions between claims and evidence), factuality (can it be verified, is there a source), the reader's view (missing background, ambiguity), completeness (risks and counterexamples it does not mention) |
| Proposal, plan | Feasibility, whether the cost and effort are reasonable, overlooked risks, fragile premises (what happens if a premise breaks) |

For a target not in the table, design the angles yourself at this granularity. When the user specifies angles, they take priority; if they are fewer than three, add more.

Before launching the subagents, show the user the chosen angles, one short line each (do not wait for approval; showing them as you launch is fine).

## 3. Launch the subagents in parallel

Launch **one subagent per angle**, in parallel, as **multiple Agent tool calls in a single message**. Do not launch them one after another. Do not share angles or results between agents (to keep them independent).

Each agent's prompt follows this template:

```
You are an adversarial reviewer. Do not defend the target; your only job is to find its defects.

## Target
<the target's content, or paths or fetch commands with instructions to read them>

## Your angle
<angle name>: <one or two sentences on what to doubt from this angle>

## Rules
- Focus on your angle. But if you notice a critical-level defect outside it, report it marked "outside my angle". Do not silently drop a serious defect that falls between the angles
- Do not praise. Do not list good points
- Attach to every finding "where" and "what happens" (a concrete failure scenario or counterexample)
- Separate guesses from confirmed facts. For code, actually read the relevant lines to confirm
- Prefer findings that could damage the target's value over nitpicks
- If there are truly no findings, you may report zero. Do not force them

## Severity
- critical: a defect that makes the target fail its purpose, or that will almost certainly cause real harm
- major: a defect that causes real harm under specific conditions, or that seriously damages the target's value if left alone
- minor: a defect that does not lead directly to real harm but lowers quality

## Output format
For each finding:
- Severity: critical / major / minor
- Location: file:line, or a section name
- Finding: one or two sentences
- Failure scenario: the concrete situation in which this defect causes real harm
```

Use the `general-purpose` subagent_type. Even where a dedicated code-review agent is available, this skill controls the angles and rules itself, so prefer passing the adversarial prompt above to general-purpose.

**Detect agent failures.** When an agent returns an error, an empty reply, or a reply that ignores its angle (for example, only generalities without reading the target), do not use the result; relaunch it once with the same prompt. If it still cannot be recovered, treat that angle as "could not be reviewed" (see step 4).

## 4. Verify, merge and report the results

Once every agent's result (or a settled "could not be reviewed") is in:

1. **Check for contamination**: before reading the findings, the parent checks whether the subagents dirtied the repository. When the target is a git repository, run at least these:

   ```bash
   git status --porcelain --ignored
   git log --oneline @{upstream}..HEAD   # without an upstream, the difference from the target branch
   ```

   The subagents are told to stay read-only, but do not assume they comply. A typical failure: a subagent does not notice that creating a temporary directory (`mktemp -d` and the like) failed, the empty variable degrades into a relative path, and it runs `git init` / `git commit` right under the repository being reviewed. Git ignores the broken nested `.git`, so the commits land in the parent repository. It fails not as "nothing happens" but as "the main repository gets dirty"

   If you find contamination, report it to the user before merging anything. **Do not run destructive recovery commands (`git reset --hard`, deleting directories, and so on) yourself; show the commands and leave running them to the user**
2. **Verify the findings**: the parent actually reads the location each finding refers to. Rereading everything is unnecessary; a partial read of the cited location (Read with offset/limit, `git diff` of the relevant file, and so on) is enough. Discard only the findings that reading confirms are wrong. Do not discard findings you have no way to check or cannot judge; keep them marked "unverified". Never accept or reject a finding on plausibility alone without reading
3. **Merge duplicates**: when several angles report the same defect, merge them into one. But **do not treat agreement as grounds for confidence**. Every agent runs on the same model with prompts the same parent wrote, so agreement is not independent corroboration but may be a correlated error (the same misreading, the same hallucination). Do not trust agreed findings; send them to the verification in item 2 first
4. **Recalibrate severity**: against the template's severity definitions, the parent corrects self-reported severities that are clearly too high or too low. Assume that the adversarial role tends to inflate severity
5. **Sort by severity**: critical → major → minor

Report in this structure:

- A two-to-three-sentence summary first (whether there are fatal problems, and the overall assessment)
- The list of findings (severity, angle, location, content, failure scenario; state whether each is verified or unverified)
- Any angle with zero findings, stated as such ("no findings from the security angle", and so on)
- **Report the angles that could not be reviewed clearly distinct from "no findings"**. Presenting an angle that could not be reviewed as "no problems" is the worst possible mistake for this skill's output
- Unverified findings and points that need the user's judgment, presented separately

**Do not fix anything.** This skill's output is the review report only. Start on fixes only when the user asks for them.
