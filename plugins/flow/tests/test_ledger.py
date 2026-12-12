import json
import os
import sys
import tempfile
import unittest

from helpers import run, run_json, script

SCRIPT = script("skills", "test-optimize", "scripts", "ledger.py")
sys.path.insert(0, os.path.dirname(SCRIPT))

from ledger import LedgerError, analyze, check_removal, load, matrix, record  # noqa: E402


def row(mid, ran, failed=(), exit_code=None, round_=1, **overrides):
    description = {"file_line": "a.js:1", "original": "a < b", "replacement": "a <= b",
                   "behavior": "boundary", "command": "node --test", **overrides}
    return dict(id=mid, round=round_, ran=ran,
                failures=[{"test": t, "line": "assert"} for t in failed],
                exit_code=(1 if failed else 0) if exit_code is None else exit_code,
                **description)


class LedgerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "ledger.jsonl")

    def load(self):
        return load(self.path)

    def test_status_is_derived_and_errors_stay_out_of_the_matrix(self):
        record(self.path, [
            row("M1", ["t::a"], failed=["t::a"]),
            row("M2", ["t::a"]),
            row("M3", [], exit_code=1),
            row("M4", [], exit_code=0),
        ])
        a = analyze(self.load())
        self.assertEqual((a["survived"], a["errors"]), (["M2"], ["M3", "M4"]))
        self.assertEqual(a["mutation_ids"], ["M1", "M2"])

    def test_later_rounds_merge_and_the_latest_counts(self):
        record(self.path, [row("M1", ["t::a"])])
        round_2 = {"id": "M1", "round": 2, "ran": ["t::a", "t::b"],
                   "failures": [{"test": "t::b", "line": "x"}], "exit_code": 1}
        record(self.path, [round_2])
        record(self.path, [round_2])
        (m,) = self.load()
        self.assertEqual([r["round"] for r in m["rounds"]], [1, 2])
        self.assertEqual(analyze([m])["sole_killers"], [{"mutation": "M1", "test": "t::b"}])

    def test_failing_tests_count_as_ran(self):
        record(self.path, [row("M1", ["t::a"], failed=["t::b"])])
        self.assertEqual(self.load()[0]["rounds"][0]["ran"], ["t::a", "t::b"])

    def test_rejects_malformed_rows(self):
        cases = [
            [{"id": "M1", "round": 1, "ran": [], "failures": [], "exit_code": 0}],
            [row("M1", "t::a")],
            [row("M1", ["t::a"], exit_code=True)],
            [row("M1", ["t::a"], round_="1")],
        ]
        for rows in cases:
            with self.subTest(rows=rows):
                with self.assertRaises(LedgerError):
                    record(self.path, rows)
        with self.assertRaisesRegex(LedgerError, "row 2: new mutation M2 needs original"):
            record(self.path, [row("M1", ["t::a"]),
                               {k: v for k, v in row("M2", ["t::a"]).items() if k != "original"}])
        record(self.path, [row("M1", ["t::a"])])
        with self.assertRaisesRegex(LedgerError, "row 1: M1 changes original"):
            record(self.path, [dict(row("M1", ["t::a"], round_=2), original="other")])

    def test_matrix_lists(self):
        record(self.path, [
            row("M1", ["u::a", "u::b", "u::c", "u::z"], failed=["u::a", "u::b"]),
            row("M2", ["u::b", "u::c", "u::z"], failed=["u::b"]),
            row("M3", ["u::a", "u::d"], failed=["u::d"]),
            row("M4", ["u::c", "u::d"], failed=["u::c", "u::d"]),
        ])
        a = analyze(self.load())
        self.assertEqual(a["zero_kill"], ["u::z"])
        self.assertIn({"test": "u::a", "by": "u::b"}, a["subsumed"])
        self.assertEqual(a["sole_killers"], [{"mutation": "M2", "test": "u::b"},
                                             {"mutation": "M3", "test": "u::d"}])
        self.assertIn("| u::a | K |  | - |  |", matrix(a))

    def test_subsumed_compares_only_mutations_both_tests_ran(self):
        record(self.path, [
            row("M1", ["unit::a"], failed=["unit::a"]),
            row("M2", ["unit::a", "e2e::b"], failed=["unit::a", "e2e::b"]),
            row("M3", ["unit::a", "e2e::b"], failed=["unit::a"]),
        ])
        a = analyze(self.load())
        self.assertEqual(a["subsumed"], [{"test": "e2e::b", "by": "unit::a"}])

    def test_no_vacuous_subsumption(self):
        record(self.path, [
            row("M1", ["unit::a"], failed=["unit::a"]),
            row("M2", ["unit::a", "e2e::b"], failed=["e2e::b"]),
        ])
        self.assertEqual(analyze(self.load())["subsumed"], [])

    def test_equal_kill_sets_are_a_pair_and_removal_is_cumulative(self):
        record(self.path, [row("M1", ["t::a", "t::b"], failed=["t::a", "t::b"])])
        a = analyze(self.load())
        self.assertEqual((a["subsumed"], a["equal_pairs"]), ([], [["t::a", "t::b"]]))
        self.assertEqual(check_removal(self.path, ["t::a"]), {"orphaned": []})
        self.assertEqual(check_removal(self.path, ["t::a", "t::b"]), {"orphaned": ["M1"]})

    def test_command_line(self):
        rows = os.path.join(os.path.dirname(self.path), "rows.json")
        with open(rows, "w", encoding="utf-8") as f:
            json.dump([row("M1", ["t::a"], failed=["t::a"],
                           original='say("$x" `y` \\n)')], f)
        out = os.path.join(os.path.dirname(self.path), "matrix.md")

        run_json(self, SCRIPT, "record", self.path, rows)
        self.assertEqual(self.load()[0]["original"], 'say("$x" `y` \\n)')
        self.assertEqual(run_json(self, SCRIPT, "build", self.path, out)["sole_killers"],
                         [{"mutation": "M1", "test": "t::a"}])
        self.assertTrue(os.path.exists(out))
        self.assertEqual(run_json(self, SCRIPT, "check-removal", self.path, "--remove", "t::a"),
                         {"orphaned": ["M1"]})
        self.assertEqual(run(SCRIPT, "record", self.path, out).returncode, 1)


if __name__ == "__main__":
    unittest.main()
