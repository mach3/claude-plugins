# polish flow

The steps of `SKILL.md` as a diagram. `SKILL.md` is authoritative.

```mermaid
flowchart TD
    start(["/flow:polish<br/>on its own or from /flow:build"]) --> s1

    subgraph S1["1. Establish the review scope"]
        s1["Settle base / intent / excluded<br/>always run scope.py (--base when passed)"] --> s1b["task-owned = changes from base − excluded<br/>A / D = union of added / deleted kinds<br/>find the checks to rerun"]
    end

    s1 -- "scope.py fails or warns" --> askBase(["Ask the user"])
    s1b -- "nothing task-owned / ownership unclear" --> stop(["Stop"])

    s1b --> scan

    subgraph S2["2. Static quality scan"]
        scan["fallow audit (with base)<br/>only where adopted, through the package manager"] --> scanR{"Result"}
        scanR -- "not adopted" --> scanSkip["Record the reason"]
        scanR -- "ran" --> scanRan["Drop findings from excluded changes<br/>confirm dead code with --trace"]
        scanR -- "exit 2 or more" --> scanErr["Record the error and residual risk"]
    end

    scanSkip --> simp
    scanRan --> simp
    scanErr --> simp

    subgraph S3["3. Simplification pass"]
        simp{"code or test in A ∪ D?"}
        simp -- "No" --> simpSkip["Record A and D"]
        simp -- "Yes" --> simplify["/simplify<br/>focus: intent + remaining scan findings"]
        simplify --> recheck1["Rerun the checks"]
        recheck1 -- "correctness issue" --> defect{"Fixable within the intent?"}
        defect -- "Yes" --> defectFix["Fix as a defect"]
        defect -- "No" --> defectReport["Report it"]
    end

    simpSkip --> coptQ
    recheck1 --> coptQ
    defectFix --> coptQ
    defectReport --> coptQ

    subgraph S4["4. Comment optimization"]
        coptQ{"Rerun scope.py<br/>comment, code or test in A?"}
        coptQ -- "No" --> coptNo["Record A and D"]
        coptQ -- "Yes" --> copt["/flow:comment-optimize<br/>pass base / excluded, no --dry-run"] --> coptR{"Result"}
        coptR -- "no comments in scope" --> coptSkip["Record the reason"]
        coptR -- "ran" --> coptOut["Changed comments, code and tests become task-owned<br/>keep the comment-replacing tests, the patch, the proposed extractions<br/>verify comment/code disagreements as defect candidates"]
    end

    coptNo --> topt
    coptSkip --> topt
    coptOut --> topt

    subgraph S5["5. Test optimization"]
        topt{"Rerun scope.py<br/>code or test in A ∪ D<br/>and a command that runs tests?"}
        topt -- "No" --> toptSkip["Record A and D<br/>or the missing command"]
        topt -- "Yes" --> toptRun["/flow:test-essentials<br/>pass base / intent / excluded<br/>and the comment-replacing tests"]
        toptRun --> toptOut["Added or edited tests become task-owned<br/>off-list tests, required cases left without a test,<br/>cases only a live run or reading can check<br/>and gaps over the caps go to the report"]
    end

    toptSkip --> prin
    toptOut --> prin

    subgraph S6["6. Principles review"]
        prin{"Rerun scope.py<br/>code in A ∪ D?"}
        prin -- "No" --> prinSkip["Record A and D"]
        prin -- "Yes" --> prinRun["/flow:principles review --base (once)<br/>model-the-domain / boundary / type-system /<br/>idempotent / shared-state / fix-root-causes"]
        prinRun --> prinTriage["Verify each finding<br/>must / should: fix within the intent<br/>design or scope changes go to the report"]
        prinTriage --> recheckP["Rerun the affected checks"]
    end

    prinSkip --> reviewQ
    recheckP --> reviewQ

    subgraph S7["7. Defect review"]
        reviewQ{"Rerun scope.py<br/>code, test, doc or config in A ∪ D?"}
        reviewQ -- "No" --> reviewNo["Record A and D"]
        reviewQ -- "Yes" --> review["/code-review high --include-nits --max-findings all<br/>criteria: intent and base"] --> t0["Record tree T0 (worktree_tree.py)"]
        t0 --> triage["Verify each finding, nit included<br/>fix what the code confirms / investigate the unresolved<br/>nit: only when shown, met in realistic use, and small to fix<br/>the rest: report, marking what still needs a decision"]
        triage --> addTest["Fix that adds a behavior no test guards, here as in every step:<br/>failing test first, or record it as untested"]
        addTest --> recheck2["Check the task diff, rerun the affected checks"]
        recheck2 --> material{"Did fixes materially change control flow, contracts,<br/>persistence, concurrency, security or tests?"}
        material -- "Yes" --> t1["Record tree T1"] --> review2["Closing /code-review medium --include-nits --max-findings all (once)<br/>target: git diff T0 T1 on the edited files<br/>no tree: the files and a description of each fix<br/>same rules for its findings"]
    end

    reviewNo --> s6
    material -- "No" --> s6
    review2 --> s6

    subgraph S8["8. Final verification and report"]
        s6["Excluded unchanged, nothing staged or committed, branch unchanged<br/>final checks"] --> rescan{"Did the scan run?"}
        rescan -- "Yes" --> rescan2["Rerun fallow audit<br/>handle or report new findings"]
        rescan -- "No" --> unseen
        rescan2 --> unseen["Record tree T2, list the fixes no review has seen<br/>T1..T2 when the closing pass ran, T0..T2 when not<br/>no tree or step 7 skipped: from the edits made"]
        unseen --> report["Report<br/>changes stay uncommitted"]
    end

    report --> done(["Done"])
```
