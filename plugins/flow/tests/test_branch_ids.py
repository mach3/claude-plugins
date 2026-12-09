import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "skills", "commit", "scripts"))

from branch_ids import parse  # noqa: E402


class PrefixTest(unittest.TestCase):
    def test_ticket(self):
        r = parse("feature/PROJ-123-add-login")
        self.assertEqual((r["prefix"], r["prefix_kind"], r["confirm_prefix"]),
                         ("PROJ-123", "ticket", False))

    def test_version_needs_confirmation(self):
        r = parse("release/v2.1.0")
        self.assertEqual((r["prefix"], r["prefix_kind"], r["confirm_prefix"]),
                         ("v2.1.0", "version", True))

    def test_version_without_v(self):
        self.assertEqual(parse("hotfix/1.2.3-patch")["prefix"], "1.2.3")

    def test_date_needs_confirmation(self):
        r = parse("deploy/20260319-fix")
        self.assertEqual((r["prefix"], r["prefix_kind"], r["confirm_prefix"]),
                         ("20260319", "date", True))

    def test_dashed_date(self):
        self.assertEqual(parse("batch/2026-03-19")["prefix"], "2026-03-19")

    def test_ticket_wins_over_version(self):
        self.assertEqual(parse("release/PROJ-9-v2.1.0")["prefix_kind"], "ticket")

    def test_nothing(self):
        r = parse("feat/add-user-auth")
        self.assertEqual((r["prefix"], r["prefix_kind"], r["confirm_prefix"], r["issue"]),
                         (None, None, False, None))

    def test_detached_head(self):
        self.assertIsNone(parse("")["prefix"])


class IssueTest(unittest.TestCase):
    def test_issue_number(self):
        r = parse("fix/42-login-redirect")
        self.assertEqual((r["prefix"], r["issue"]), (None, 42))

    def test_ticket_digits_are_not_an_issue(self):
        self.assertIsNone(parse("feature/PROJ-123-add-login")["issue"])

    def test_date_digits_are_not_an_issue(self):
        self.assertIsNone(parse("batch/2026-03-19")["issue"])

    def test_eight_digits_are_not_an_issue(self):
        self.assertIsNone(parse("deploy/20260319-fix")["issue"])

    def test_issue_alongside_ticket(self):
        r = parse("feat/PROJ-1-42-thing")
        self.assertEqual((r["prefix"], r["issue"]), ("PROJ-1", 42))

    def test_issue_with_underscore(self):
        self.assertEqual(parse("fix/42_login")["issue"], 42)

    def test_digits_inside_a_word_are_not_an_issue(self):
        self.assertIsNone(parse("feat/oauth2-login")["issue"])


if __name__ == "__main__":
    unittest.main()
