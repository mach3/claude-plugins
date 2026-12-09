"""Decisions and how they are combined."""

STRENGTH = {"ask": 1, "deny": 2}


class Decision(Exception):
    """An ask or deny decision. Also raised to stop a check part way through.

    rule is the Rule that produced it, or None when it came from code (git push analysis, rm checks, ...).
    """

    def __init__(self, decision, reason, rule=None):
        if decision not in STRENGTH:
            raise ValueError(f"unknown decision: {decision}")
        super().__init__(reason)
        self.decision = decision
        self.reason = reason
        self.rule = rule


class Verdict:
    """Keep every decision, and the strongest of them as best (deny > ask). Between equals, keep the first."""

    def __init__(self):
        self.best = None
        self.decisions = []
        self.origin_cwd = None  # the working directory when the command started (before any cd)

    def add(self, decision):
        self.decisions.append(decision)
        if self.best is None or STRENGTH[decision.decision] > STRENGTH[self.best.decision]:
            self.best = decision
