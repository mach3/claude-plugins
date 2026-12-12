import json
import os
import subprocess
import sys
import tempfile
import unittest

from helpers import script  # noqa: E402

SCRIPTS = os.path.dirname(script("scripts", "branch_ids.py"))
sys.path.insert(0, SCRIPTS)

from branch_ids import parse  # noqa: E402


class ParseTest(unittest.TestCase):
    def test_parse(self):
        subjects = ["PROJ-7 feat: add x", "AB2-1 fix: y", "chore: z"]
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
            # A key no recent subject starts with may be a word, not a ticket.
            "fix/UTF-8-decoding": ("UTF-8", "ticket", True, None),
        }
        for branch, expected in cases.items():
            with self.subTest(branch=branch):
                r = parse(branch, subjects)
                self.assertEqual((r["prefix"], r["prefix_kind"], r["confirm_prefix"], r["issue"]),
                                 expected)

    def test_linked_issue(self):
        cases = {
            "fix/42-login-redirect": 42,
            "fix/42_login": 42,
            "feat/7": 7,
            "chore/upgrade-node-20": None,
            "chore/2025-12-13-cleanup": None,
            "release/20251213": None,
            "feat/add-2fa-step-3": None,
            "feat/PROJ-1-42-thing": None,
            "feature/42x-thing": None,
            "42-thing": None,
        }
        for branch, expected in cases.items():
            with self.subTest(branch=branch):
                self.assertEqual(parse(branch)["linked_issue"], expected)

    def test_reads_the_current_branch_and_history(self):
        with tempfile.TemporaryDirectory() as repo:
            def git(*args):
                subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
                                "-c", "commit.gpgsign=false", *args],
                               cwd=repo, check=True, capture_output=True)
            git("init", "-q")
            git("checkout", "-q", "-b", "feat/PROJ-2-42-login")
            git("commit", "-q", "--allow-empty", "-m", "PROJ-1 chore: start")
            result = subprocess.run([sys.executable, os.path.join(SCRIPTS, "branch_ids.py")],
                                    cwd=repo, capture_output=True, text=True, check=True)
        r = json.loads(result.stdout)
        self.assertEqual((r["prefix"], r["confirm_prefix"], r["issue"]), ("PROJ-2", False, 42))


if __name__ == "__main__":
    unittest.main()
