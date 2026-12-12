#!/usr/bin/env python3
"""Keep test-optimize's mutation ledger and derive the kill matrix from it.

The ledger is JSON Lines, one object per mutation: id, file_line, original,
replacement, behavior, command, and rounds, a list of
{round, ran, failures: [{test, line}], exit_code}. Test ids are
"<test file relative to the root>::<full test name>". A mutation's status in a
round is derived: "killed" when any test failed, "survived" when the command
exited 0 and at least one test ran, and "error" otherwise.

usage:
  ledger.py record LEDGER ROWS_JSON
      Merge one round's rows (a JSON array) into LEDGER by id. A new id must
      carry file_line, original, replacement, behavior and command; a known id
      must not change them. Recording the same round again replaces it. A failing
      test missing from ran is added to it.
  ledger.py build LEDGER MATRIX_MD
      Write the kill matrix from each mutation's latest round (K = ran and
      failed, - = ran and passed, blank = did not run) and print JSON:
      zero_kill, subsumed [{test, by}], equal_pairs, sole_killers
      [{mutation, test}], survived, errors.
  ledger.py check-removal LEDGER --remove TEST...
      Print JSON {"orphaned": [...]}: the mutations that no test would kill
      once every TEST given is removed. Pass every removal decided so far.
"""
import json
import os
import sys
from collections import namedtuple

DESCRIPTION = ("file_line", "original", "replacement", "behavior", "command")
Latest = namedtuple("Latest", "status ran killed")


class LedgerError(Exception):
    pass


def load(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def store(path, mutations):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for m in mutations:
            f.write(json.dumps(m, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def parse_row(row, position):
    def fail(why):
        raise LedgerError("row %d: %s" % (position, why))

    if not isinstance(row, dict):
        fail("not an object")
    if not isinstance(row.get("id"), str) or not row["id"]:
        fail("id must be a non-empty string")
    for key in ("round", "exit_code"):
        if not isinstance(row.get(key), int) or isinstance(row[key], bool):
            fail("%s must be an integer" % key)
    ran = row.get("ran")
    if not isinstance(ran, list) or not all(isinstance(t, str) for t in ran):
        fail("ran must be a list of test ids")
    failures = row.get("failures")
    if not isinstance(failures, list) or not all(
            isinstance(f, dict) and isinstance(f.get("test"), str)
            and isinstance(f.get("line"), str) for f in failures):
        fail("failures must be a list of {test, line} strings")
    description = {k: row[k] for k in DESCRIPTION if k in row}
    if not all(isinstance(v, str) for v in description.values()):
        fail("%s must be strings" % ", ".join(DESCRIPTION))
    failed = [f["test"] for f in failures]
    result = {"round": row["round"],
              "ran": ran + [t for t in dict.fromkeys(failed) if t not in ran],
              "failures": [{"test": f["test"], "line": f["line"]} for f in failures],
              "exit_code": row["exit_code"]}
    return row["id"], description, result


def record(ledger, rows):
    if not isinstance(rows, list):
        raise LedgerError("the rows file must hold a JSON array")
    by_id = {m["id"]: m for m in load(ledger)}
    for position, row in enumerate(rows, 1):
        mid, description, result = parse_row(row, position)
        known = by_id.get(mid)
        if known is None:
            missing = [k for k in DESCRIPTION if k not in description]
            if missing:
                raise LedgerError("row %d: new mutation %s needs %s"
                                  % (position, mid, ", ".join(missing)))
            known = dict(id=mid, rounds=[], **description)
            by_id[mid] = known
        else:
            changed = [k for k, v in description.items() if known[k] != v]
            if changed:
                raise LedgerError("row %d: %s changes %s of a recorded mutation"
                                  % (position, mid, ", ".join(changed)))
        known["rounds"] = [r for r in known["rounds"] if r["round"] != result["round"]]
        known["rounds"].append(result)
        known["rounds"].sort(key=lambda r: r["round"])
    store(ledger, by_id.values())


def latest(mutation):
    r = mutation["rounds"][-1]
    killed = {f["test"] for f in r["failures"]}
    ran = set(r["ran"])
    if killed:
        status = "killed"
    elif r["exit_code"] == 0 and ran:
        status = "survived"
    else:
        status = "error"
    return Latest(status, ran, killed)


def results(mutations):
    return {m["id"]: latest(m) for m in mutations if m["rounds"]}


def analyze(mutations):
    res = results(mutations)
    usable = {mid: v for mid, v in res.items() if v.status != "error"}
    tests = sorted({t for v in usable.values() for t in v.ran})
    ran_by = {t: {mid for mid, v in usable.items() if t in v.ran} for t in tests}
    kills = {t: {mid for mid, v in usable.items() if t in v.killed} for t in tests}

    subsumed, equal_pairs = [], []
    for a in tests:
        for b in tests:
            if a == b or not kills[a]:
                continue
            if kills[a] == kills[b]:
                if a < b:
                    equal_pairs.append([a, b])
                continue
            shared = kills[a] & ran_by[b]
            if shared and shared <= kills[b]:
                subsumed.append({"test": a, "by": b})

    killers = {mid: sorted(v.killed) for mid, v in usable.items()}
    return {
        "tests": tests,
        "ran_by": ran_by,
        "kills": kills,
        "mutation_ids": [m["id"] for m in mutations if m["id"] in usable],
        "zero_kill": [t for t in tests if ran_by[t] and not kills[t]],
        "subsumed": subsumed,
        "equal_pairs": equal_pairs,
        "sole_killers": [{"mutation": mid, "test": ks[0]}
                         for mid, ks in killers.items() if len(ks) == 1],
        "survived": sorted(mid for mid, v in usable.items() if v.status == "survived"),
        "errors": sorted(mid for mid, v in res.items() if v.status == "error"),
    }


def matrix(a):
    ids = a["mutation_ids"]
    lines = ["| test | " + " | ".join(ids) + " |", "|---|" + "---|" * len(ids)]
    for t in a["tests"]:
        cells = ["K" if mid in a["kills"][t] else "-" if mid in a["ran_by"][t] else ""
                 for mid in ids]
        lines.append("| " + t.replace("|", "\\|") + " | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def build(ledger, out):
    a = analyze(load(ledger))
    with open(out, "w", encoding="utf-8") as f:
        f.write(matrix(a))
    return {k: a[k] for k in ("zero_kill", "subsumed", "equal_pairs", "sole_killers",
                              "survived", "errors")}


def check_removal(ledger, removed):
    removed = set(removed)
    orphaned = [mid for mid, v in results(load(ledger)).items()
                if v.status == "killed" and v.killed <= removed]
    return {"orphaned": orphaned}


USAGE = ("usage: ledger.py record LEDGER ROWS_JSON | build LEDGER MATRIX_MD"
         " | check-removal LEDGER --remove TEST...\n")


def main(argv):
    args = argv[1:]
    try:
        if args[:1] == ["record"] and len(args) == 3:
            with open(args[2], encoding="utf-8") as f:
                try:
                    rows = json.load(f)
                except ValueError as e:
                    raise LedgerError("%s is not valid JSON: %s" % (args[2], e))
            record(args[1], rows)
        elif args[:1] == ["build"] and len(args) == 3:
            print(json.dumps(build(args[1], args[2]), ensure_ascii=False))
        elif args[:1] == ["check-removal"] and len(args) >= 4 and args[2] == "--remove":
            print(json.dumps(check_removal(args[1], args[3:]), ensure_ascii=False))
        else:
            sys.stderr.write(USAGE)
            return 2
    except LedgerError as e:
        sys.stderr.write("ledger.py: %s\n" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
