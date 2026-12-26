# build flow

The steps of `SKILL.md` as a diagram. `SKILL.md` is authoritative. For step 5, see `../polish/flow.md`.

```mermaid
flowchart TD
    start(["/flow:build"]) --> s1

    subgraph S1["1. Resolve the plan and baseline"]
        s1["Find the plan<br/>issue (issue_body.py read) / local document / conversation"] --> s1b["Read CLAUDE.md<br/>record the baseline<br/>status, existing changes, starting HEAD"]
        s1b --> s1c["Map the plan onto the code<br/>files, symbols, tests, commands"]
    end

    s1 -- "no plan / not implementation-ready" --> stopPlan(["Stop: name the missing decisions<br/>an issue without a plan (stage.py --for build): name /flow:plan"])
    s1 -- "issue without a plan,<br/>user said to proceed" --> s1b
    s1b -- "ownership of existing changes unclear" --> askOwner(["Stop: ask the user"])

    s1c --> gate{"2. Readiness gate"}
    gate -- "READY" --> s3
    gate -- "READY WITH<br/>MECHANICAL CORRECTIONS" --> fixPlan["Correct and record the stale facts"] --> s3
    gate -- "NOT READY" --> askGap["Name the gap and ask"] --> gate

    subgraph S3["3. Create the task branch"]
        s3{"Is the base safe and unambiguous?"} -- "Yes" --> s3b{"Do existing changes belong to another task?"}
        s3b -- "No" --> s3c{"Does the branch name collide?"}
        s3c -- "No" --> s3d["git switch -c a new branch"]
    end
    s3 -- "No" --> askBase(["Ask the user"])
    s3b -- "Yes" --> stopDirty(["Stop: explain what would be carried over"])
    s3c -- "Yes" --> askReuse(["Ask: reuse the branch or pick another name"])

    s3d --> s4p

    subgraph S4["4. Implement the plan"]
        s4p["/flow:principles (apply)<br/>fix-root-causes / boundary / type-system / build-the-lever<br/>on a conflict, follow the plan and record it"] --> s4
        s4["Implementation unit<br/>reread the target → smallest change → diff and a narrow check"] --> s4more{"Units left?"}
        s4more -- "Yes" --> s4
        s4more -- "No" --> s4c["formatter / static checks / focused tests"]
    end

    s4c --> sr["5. /flow:polish<br/>base: starting HEAD / intent: the plan and completion criteria<br/>excluded: existing changes carried over"]
    sr -- "correctness issue that needs<br/>a plan-level decision" --> s4
    sr --> s6

    subgraph S6["6. Final verification and handoff"]
        s6["Check against the baseline and plan (prove-it-works)<br/>no unrelated change, no commit"] --> report["Report<br/>including the polish result and skipped steps<br/>changes stay uncommitted<br/>next step from stage.py"]
    end

    report --> done(["Done: waiting for the user's review"])
```
