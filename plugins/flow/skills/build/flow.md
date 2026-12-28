# build flow

The steps of `SKILL.md` as a diagram. `SKILL.md` is authoritative. For step 5, see `../polish/flow.md`.

```mermaid
flowchart TD
    start(["/flow:build"]) --> s1

    subgraph S1["1. Resolve the plan and baseline"]
        s1["Find the plan<br/>issue (issue_body.py read) / local document / conversation"] --> s1w{"Where to build?"}
        s1w -- "not clear which place the user wants:<br/>in the main checkout, or another worktree asked for" --> askWhere["Ask once: a new worktree, an existing one<br/>or the current checkout"]
        s1w -- "told to stay, already in the worktree asked for,<br/>or no other worktree asked for and in a linked worktree<br/>or on the issue's task branch" --> s1b["Read CLAUDE.md<br/>record the baseline<br/>status, existing changes, starting HEAD"]
        s1w -- "another worktree asked for,<br/>and clear which one" --> move["Move the session<br/>/worktree:init, /worktree:enter or EnterWorktree"]
        askWhere -- "current checkout" --> s1b
        askWhere -- "a worktree" --> move
        move -- "moved" --> s1b
        move -- "could not move" --> askStay{"Build in the current checkout?"}
        askStay -- "Yes" --> s1b
        s1b --> s1c["Map the plan onto the code<br/>files, symbols, tests, commands"]
    end

    askStay -- "No" --> stopMove(["Stop"])
    s1 -- "no plan / not implementation-ready" --> stopPlan(["Stop: name the missing decisions<br/>an issue without a plan (stage.py --for build): name /flow:plan"])
    s1 -- "issue without a plan,<br/>user said to proceed" --> s1w
    s1b -- "ownership of existing changes unclear" --> askOwner(["Stop: ask the user"])

    s1c --> gate{"2. Readiness gate"}
    gate -- "READY" --> s3
    gate -- "READY WITH<br/>MECHANICAL CORRECTIONS" --> fixPlan["Correct and record the stale facts"] --> s3
    gate -- "NOT READY" --> askGap["Name the gap and ask"] --> gate

    subgraph S3["3. Create the task branch"]
        s3{"Is the current branch the one to use?<br/>the one the user named, or else the issue's task branch<br/>unless the user asked for a new one"} -- "No" --> s3b{"Do existing changes belong to another task?"}
        s3b -- "No" --> s3r{"Did the user direct the reuse of another branch?"}
        s3r -- "Yes" --> s3s["git switch to it<br/>record the baseline and run the gate again"]
        s3r -- "No" --> s3a{"Is the base safe and unambiguous?"}
        s3a -- "Yes" --> s3c{"Does the branch name collide?"}
        s3c -- "No" --> s3u{"On a new worktree's unused branch?"}
        s3u -- "Yes" --> s3m["git branch -m to the task branch"]
        s3u -- "No" --> s3d["git switch -c a new branch"]
    end
    s3a -- "No" --> askBase(["Ask the user"])
    s3b -- "Yes" --> stopDirty(["Stop: explain what would be carried over"])
    s3c -- "Yes" --> askReuse(["Ask: reuse the branch or pick another name<br/>checked out in another worktree: another name or stop"])

    s3 -- "Yes" --> s4p
    s3s --> s4p
    s3m --> s4p
    s3d --> s4p

    subgraph S4["4. Implement the plan"]
        s4p["/flow:principles (apply)<br/>fix-root-causes / boundary / type-system / build-the-lever<br/>on a conflict, follow the plan and record it"] --> s4
        s4["Implementation unit<br/>reread the target → smallest change → diff and a narrow check"] --> s4more{"Units left?"}
        s4more -- "Yes" --> s4
        s4more -- "No" --> s4c["formatter / static checks / focused tests"]
    end

    s4c --> sr["5. /flow:polish<br/>base: starting HEAD / intent: the plan and completion criteria<br/>excluded: existing changes carried over, setup's included"]
    sr -- "correctness issue that needs<br/>a plan-level decision" --> s4
    sr --> s6

    subgraph S6["6. Final verification and handoff"]
        s6["Check against the baseline and plan (prove-it-works)<br/>no unrelated change, no commit"] --> report["Report<br/>including the polish result and skipped steps<br/>changes stay uncommitted<br/>next step from stage.py"]
    end

    report --> done(["Done: waiting for the user's review"])
```
