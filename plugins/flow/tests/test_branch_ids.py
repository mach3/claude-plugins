import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "..", "skills", "commit", "scripts")
sys.path.insert(0, SCRIPTS)

from branch_ids import parse  # noqa: E402


class ParseTest(unittest.TestCase):
    def test_parse(self):
        # branch: (prefix, prefix_kind, confirm_prefix, issue)
        cases = {
            "feature/PROJ-123-add-login": ("PROJ-123", "ticket", False, None),
            "feat/AB2-123-x": ("AB2-123", "ticket", False, None),
            "release/PROJ-9-v2.1.0": ("PROJ-9", "ticket", False, None),
            "release/v2.1.0": ("v2.1.0", "version", True, None),
            "hotfix/1.2.3-patch": ("1.2.3", "version", True, None),
            "deploy/20260319-fix": ("20260319", "date", True, None),
            "batch/2026-03-19": ("2026-03-19", "date", True, None),
            "fix/42-login-redirect": (None, None, False, 42),
            "fix/42_login": (None, None, False, 42),
            "feat/PROJ-1-42-thing": ("PROJ-1", "ticket", False, 42),
            "feat/oauth2-login": (None, None, False, None),
            "feat/add-user-auth": (None, None, False, None),
        }
        for branch, expected in cases.items():
            with self.subTest(branch=branch):
                r = parse(branch)
                self.assertEqual((r["prefix"], r["prefix_kind"], r["confirm_prefix"], r["issue"]),
                                 expected)

    def test_reads_the_current_branch(self):
        with tempfile.TemporaryDirectory() as repo:
            subprocess.run(["git", "init", "-q", repo], check=True)
            subprocess.run(["git", "checkout", "-q", "-b", "fix/42-login"], cwd=repo, check=True)
            result = subprocess.run([sys.executable, os.path.join(SCRIPTS, "branch_ids.py")],
                                    cwd=repo, capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(result.stdout)["issue"], 42)


if __name__ == "__main__":
    unittest.main()
