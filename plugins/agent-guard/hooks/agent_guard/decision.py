"""Decisions and how they are combined."""

STRENGTH = {"ask": 1, "deny": 2}


class Decision(Exception):
    """An ask or deny decision. Also raised to stop a check part way through."""

    def __init__(self, decision, reason):
        if decision not in STRENGTH:
            raise ValueError(f"unknown decision: {decision}")
        super().__init__(reason)
        self.decision = decision
        self.reason = reason


class Verdict:
    """Keep the strongest of several decisions (deny > ask). Between equals, keep the first."""

    def __init__(self):
        self.best = None
        self.origin_cwd = None  # the working directory when the command started (before any cd)

    def add(self, decision):
        if self.best is None or STRENGTH[decision.decision] > STRENGTH[self.best.decision]:
            self.best = decision
