import os
import sys
import tempfile
import unittest

from helpers import read, run, script, write

MERGE = script("scripts", "merge_issue_plan.py")
sys.path.insert(0, os.path.dirname(MERGE))

from merge_issue_plan import END, START, merge_issue_plan  # noqa: E402

PLAN = "## Implementation plan\n\n1. Change the verified path."
BLOCK = "%s\n%s\n%s" % (START, PLAN, END)


class MergeTest(unittest.TestCase):
    def test_merge(self):
        cases = {
            "appends to a body": ("Original body\n", "Original body\n\n%s\n" % BLOCK),
            "fills an empty body": ("", "%s\n" % BLOCK),
            "replaces the block in place": ("Before\n\n%s\nold\n%s\n\nAfter\n" % (START, END),
                                            "Before\n\n%s\n\nAfter\n" % BLOCK),
        }
        for name, (body, expected) in cases.items():
            with self.subTest(name):
                self.assertEqual(merge_issue_plan(body, PLAN), expected)

    def test_rejects(self):
        cases = {
            "start marker only": (START, PLAN),
            "end marker only": (END, PLAN),
            "two blocks": ("%sx%s%sy%s" % (START, END, START, END), PLAN),
            "end before start": ("%s\nx\n%s" % (END, START), PLAN),
            "empty plan": ("body", " \n"),
            "plan with a marker": ("body", "%s\nplan" % START),
        }
        for name, (body, plan) in cases.items():
            with self.subTest(name):
                with self.assertRaises(ValueError):
                    merge_issue_plan(body, plan)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            body, plan, out = (os.path.join(d, n) for n in ("body.md", "plan.md", "out.md"))
            write(body, "Body\n")
            write(plan, PLAN + "\n")
            r = run(MERGE, "--body-file", body, "--plan-file", plan, "--output", out)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(read(out), "Body\n\n%s\n" % BLOCK)

            with open(body, "wb") as f:
                f.write(b"Line one\r\nLine two\r\n\r\n" + ("%s\nold\n%s" % (START, END)).encode())
            r = run(MERGE, "--body-file", body, "--plan-file", plan, "--output", out)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(out, "rb") as f:
                self.assertEqual(f.read(), b"Line one\r\nLine two\r\n\r\n" + BLOCK.encode())

            write(body, START)
            r = run(MERGE, "--body-file", body, "--plan-file", plan, "--output", out)
            self.assertEqual(r.returncode, 1)
            self.assertIn("error:", r.stderr)


if __name__ == "__main__":
    unittest.main()
