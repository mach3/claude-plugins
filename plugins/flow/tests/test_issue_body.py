import json
import os
import sys
import tempfile
import unittest

from helpers import read as read_file, run, run_json, script, write

ISSUE_BODY = script("scripts", "issue_body.py")
sys.path.insert(0, os.path.dirname(ISSUE_BODY))

from issue_body import read  # noqa: E402
from merge_issue_plan import END, START  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")

JA_BODY = """## 概要

ログインを直す。

## 対応内容

- [ ] 手順の中のチェックボックス

```markdown
## 完了条件
- [ ] コードブロックの中は数えない
```

## 完了条件

- [ ] 未ログインで /home を開くと /login に移る
- [x] ログイン後は元のページに戻る
- テストが通る
  - 入れ子の項目は数えない

## 独自の見出し

本文

%s
## 実装計画

### 方針

方針の本文

### テスト・検証

- [ ] 計画のチェックボックス

### 独自

x
%s
""" % (START, END)


def keys(sections):
    return [s["key"] for s in sections]


class ReadTest(unittest.TestCase):
    def test_japanese_body(self):
        r = read(JA_BODY)
        self.assertEqual((r["heading_set"], r["language"], r["warnings"]), ("ja", "ja", []))
        self.assertEqual(keys(r["sections"]), ["summary", "changes", "completion_criteria", None])
        self.assertEqual(r["sections"][0], {"key": "summary", "heading": "概要",
                                            "text": "ログインを直す。"})
        self.assertEqual(r["completion_criteria"], [
            {"text": "未ログインで /home を開くと /login に移る", "checked": False},
            {"text": "ログイン後は元のページに戻る", "checked": True},
            {"text": "テストが通る", "checked": None},
        ])
        self.assertEqual(keys(r["plan"]["sections"]), ["approach", "tests", None])
        self.assertTrue(r["plan"]["text"].startswith("## 実装計画"))

    def test_this_repositorys_english_plans(self):
        for number, files_heading, tests_heading, risks_heading in [
            (6, "Files", "Tests and verification", "Risks"),
            (10, "Files to change", "Tests and verification", "Risks and mitigations"),
            (15, "Changes", "Testing and verification", "Risks"),
        ]:
            with self.subTest(issue=number):
                r = read(read_file(os.path.join(FIXTURES, "issue_%d.md" % number)))
                self.assertEqual(r["heading_set"], "en")
                headings = {s["key"]: s["heading"] for s in r["plan"]["sections"]}
                self.assertEqual(
                    (headings["files"], headings["tests"], headings["risks"]),
                    (files_heading, tests_heading, risks_heading))
                self.assertNotIn(None, keys(r["plan"]["sections"]))
                criteria = r["completion_criteria"]
                self.assertTrue(criteria)
                plan_tests = [s for s in r["plan"]["sections"] if s["key"] == "tests"][0]["text"]
                for item in criteria:
                    self.assertNotIn(item["text"], plan_tests)

    def test_heading_set_needs_two_matches_and_a_majority(self):
        cases = {
            "one heading": ("## Summary\n\nx\n", None, "en"),
            "tie": ("## Summary\n## Notes\n## 概要\n## 補足\n\nログイン\n", None, "ja"),
            "english case-insensitive": ("## SUMMARY\n## out of scope\n", "en", "en"),
            "no headings, japanese text": ("ログインできない", None, "ja"),
            "empty": ("  \n", None, None),
        }
        for name, (body, heading_set, language) in cases.items():
            with self.subTest(name):
                r = read(body)
                self.assertEqual((r["heading_set"], r["language"]), (heading_set, language))

    def test_without_completion_criteria(self):
        self.assertIsNone(read("## Summary\n## Background\n")["completion_criteria"])

    def test_numbered_or_unlisted_completion_criteria(self):
        r = read("## Summary\n\nx\n\n## Completion criteria\n\n1. A works\n2) B works\n")
        self.assertEqual(r["completion_criteria"], [{"text": "A works", "checked": None},
                                                    {"text": "B works", "checked": None}])
        r = read("## Summary\n\nx\n\n## Completion criteria\n\nA and B work.\n")
        self.assertIsNone(r["completion_criteria"])

    def test_malformed_markers_still_read(self):
        for body in [START + "\nx\n", "%s\n%s\n%s\n%s\n" % (START, END, START, END),
                     "%s\nx\n%s\n" % (END, START)]:
            with self.subTest(body=body):
                r = read("## Summary\n## Notes\n" + body)
                self.assertEqual((r["plan"], r["warnings"]), (None, ["markers"]))
                self.assertEqual(r["heading_set"], "en")

    def test_level_decides_the_key(self):
        r = read("## Changes\n\n### Changes\n\nsub\n")
        self.assertEqual(keys(r["sections"]), ["changes"])
        self.assertIn("### Changes", r["sections"][0]["text"])

    def test_crlf_body(self):
        r = read("## Summary\r\n\r\nx\r\n\r\n## Completion criteria\r\n\r\n- [ ] done\r\n")
        self.assertEqual(r["heading_set"], "en")
        self.assertEqual(r["completion_criteria"], [{"text": "done", "checked": False}])


class CliTest(unittest.TestCase):
    def test_extract_writes_the_body_byte_for_byte(self):
        with tempfile.TemporaryDirectory() as d:
            resp, out = os.path.join(d, "r.json"), os.path.join(d, "b.md")
            for body, expected in [("a\r\nb\n", "a\r\nb\n"), (None, ""), ("末尾改行なし", "末尾改行なし")]:
                with self.subTest(body=body):
                    write(resp, json.dumps({"number": 1, "body": body}))
                    self.assertIsNone(run_json(self, ISSUE_BODY, "extract", resp, out))
                    with open(out, "rb") as f:
                        self.assertEqual(f.read(), expected.encode("utf-8"))

    def test_extract_fails_on_an_api_error(self):
        with tempfile.TemporaryDirectory() as d:
            resp, out = os.path.join(d, "r.json"), os.path.join(d, "b.md")
            for content in [json.dumps({"message": "Not Found"}), "null", "not json"]:
                with self.subTest(content=content):
                    write(resp, content)
                    r = run(ISSUE_BODY, "extract", resp, out)
                    self.assertEqual(r.returncode, 1)
                    self.assertFalse(os.path.exists(out))

    def test_extract_issue_only_refuses_a_pull_request(self):
        with tempfile.TemporaryDirectory() as d:
            resp, out = os.path.join(d, "r.json"), os.path.join(d, "b.md")
            write(resp, json.dumps({"number": 22, "body": "Closes #7", "pull_request": {"url": "u"}}))
            r = run(ISSUE_BODY, "extract", "--issue", resp, out)
            self.assertEqual(r.returncode, 3, r.stderr)
            self.assertFalse(os.path.exists(out))
            self.assertEqual(run(ISSUE_BODY, "extract", resp, out).returncode, 0)

    def test_extract_issue_only_writes_an_issue(self):
        with tempfile.TemporaryDirectory() as d:
            resp, out = os.path.join(d, "r.json"), os.path.join(d, "b.md")
            write(resp, json.dumps({"number": 19, "body": "## Summary\n"}))
            self.assertIsNone(run_json(self, ISSUE_BODY, "extract", "--issue", resp, out))
            with open(out, "rb") as f:
                self.assertEqual(f.read(), b"## Summary\n")

    def test_read(self):
        result = run_json(self, ISSUE_BODY, "read", os.path.join(FIXTURES, "issue_6.md"))
        self.assertEqual(result["heading_set"], "en")

    def test_heading_set(self):
        en = "## Summary\n## Background\n"
        ja = "## 概要\n## 背景・経緯\n"
        cases = {
            "newest issue with a set": ([{"number": 3, "body": "free text"},
                                         {"number": 2, "body": ja},
                                         {"number": 1, "body": en}],
                                        {"heading_set": "ja", "issue": 2, "by": "headings"}),
            "pull requests skipped": ([{"number": 3, "body": en, "pull_request": {}},
                                       {"number": 2, "body": ja}],
                                      {"heading_set": "ja", "issue": 2, "by": "headings"}),
            "language fallback": ([{"number": 2, "body": None},
                                   {"number": 1, "body": "English text"}],
                                  {"heading_set": "en", "issue": 1, "by": "language"}),
            "nothing": ([], {"heading_set": None, "issue": None, "by": None}),
        }
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "issues.json")
            for name, (issues, expected) in cases.items():
                with self.subTest(name):
                    write(path, json.dumps(issues))
                    self.assertEqual(run_json(self, ISSUE_BODY, "heading-set", path), expected)
            write(path, json.dumps({"message": "Bad credentials"}))
            r = run(ISSUE_BODY, "heading-set", path)
            self.assertEqual(r.returncode, 1)
            self.assertIn("Bad credentials", r.stderr)


if __name__ == "__main__":
    unittest.main()
