#!/usr/bin/env python3
"""Append or replace one managed implementation-plan block in an issue body."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys


START = "<!-- implementation-plan:start -->"
END = "<!-- implementation-plan:end -->"


def find_plan_block(body: str) -> tuple[int, int] | None:
    """Return the (start, end) slice of the plan block, markers included, or None when neither
    marker appears. Raises ValueError unless the body holds exactly one START before one END."""
    start_count = body.count(START)
    end_count = body.count(END)
    if start_count == end_count == 0:
        return None
    start = body.find(START)
    end = body.find(END)
    if start_count != 1 or end_count != 1 or end < start:
        raise ValueError("issue body must contain either zero markers or one matched marker pair")
    return start, end + len(END)


def merge_issue_plan(body: str, plan: str) -> str:
    """Return the issue body with exactly one managed plan block."""
    span = find_plan_block(body)
    if START in plan or END in plan:
        raise ValueError("plan must not contain implementation-plan markers")

    normalized_plan = plan.strip()
    if not normalized_plan:
        raise ValueError("plan must not be empty")

    block = f"{START}\n{normalized_plan}\n{END}"
    if span is None:
        return f"{body.rstrip()}\n\n{block}\n" if body.strip() else f"{block}\n"
    return f"{body[:span[0]]}{block}{body[span[1]:]}"


def read_exact(path: Path) -> str:
    with path.open(encoding="utf-8", newline="") as f:
        return f.read()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--body-file", type=Path, required=True)
    parser.add_argument("--plan-file", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    try:
        result = merge_issue_plan(read_exact(args.body_file), read_exact(args.plan_file))
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    with args.output.open("w", encoding="utf-8", newline="") as f:
        f.write(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
