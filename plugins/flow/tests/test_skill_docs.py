import glob
import os
import re
import sys
import unittest

from helpers import PLUGIN_ROOT, read, script

sys.path.insert(0, os.path.dirname(script("scripts", "issue_body.py")))

from issue_body import HEADINGS  # noqa: E402

SKILLS = os.path.join(PLUGIN_ROOT, "skills")
DOCS = sorted(glob.glob(os.path.join(SKILLS, "*", "*.md")))
PATH_REF = re.compile(r"\$\{(CLAUDE_PLUGIN_ROOT|CLAUDE_SKILL_DIR)\}/([^\s`'\")\]:]+)")
SCRIPT_CALL = re.compile(r"python3 (\$\{(?:CLAUDE_PLUGIN_ROOT|CLAUDE_SKILL_DIR)\}/\S+\.py)")
FLOW_NAME = re.compile(r"/flow:([a-z0-9-]+)")
WORKTREE_NAME = re.compile(r"/worktree:([a-z0-9-]+)")
WORKTREE_SKILLS = os.path.join(os.path.dirname(PLUGIN_ROOT), "worktree", "skills")
TABLE_ROW = re.compile(r"^\| `([a-z_]+)` \| ([^|]+?) \| ([^|]+?) \|$", re.M)


def frontmatter(text):
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    return m.group(1) if m else ""


class SkillDocsTest(unittest.TestCase):
    def test_referenced_paths_exist(self):
        for doc in DOCS:
            skill_dir = os.path.dirname(doc)
            for var, rel in PATH_REF.findall(read(doc)):
                if "<" in rel or "…" in rel:
                    continue
                base = PLUGIN_ROOT if var == "CLAUDE_PLUGIN_ROOT" else skill_dir
                with self.subTest(doc=os.path.relpath(doc, PLUGIN_ROOT), path=rel):
                    self.assertTrue(os.path.exists(os.path.join(base, rel.rstrip(".,:;"))))

    def test_scripts_a_skill_runs_are_in_its_allowed_tools(self):
        for doc in glob.glob(os.path.join(SKILLS, "*", "SKILL.md")):
            text = read(doc)
            allowed = frontmatter(text)
            for path in set(SCRIPT_CALL.findall(text)):
                with self.subTest(doc=os.path.relpath(doc, PLUGIN_ROOT), script=path):
                    self.assertIn("Bash(python3 %s:*)" % path, allowed)

    def test_script_calls_are_plain_commands(self):
        for doc in glob.glob(os.path.join(SKILLS, "*", "SKILL.md")):
            text = read(doc)
            calls = [re.sub(r"<[^<>]*>", "", line[m.start():].split("`")[0])
                     for line in text.split("\n") for m in [SCRIPT_CALL.search(line)] if m]
            if not calls:
                continue
            with self.subTest(doc=os.path.relpath(doc, PLUGIN_ROOT)):
                self.assertIn("as a Bash call of its own", text)
                for line in calls:
                    self.assertNotRegex(line, r"[;&|<>\\]|\$\(")

    def test_no_personal_paths_or_skills(self):
        for doc in sorted(glob.glob(os.path.join(PLUGIN_ROOT, "*", "**", "*.*"), recursive=True)):
            if os.sep + "tests" + os.sep in doc or "__pycache__" in doc:
                continue
            text = read(doc)
            for banned in ("~/.claude/skills/", "/gh-cli"):
                with self.subTest(doc=os.path.relpath(doc, PLUGIN_ROOT), banned=banned):
                    self.assertNotIn(banned, text)

    def assert_names_exist(self, pattern, skills_dir):
        skills = set(os.listdir(skills_dir))
        for doc in DOCS:
            for name in set(pattern.findall(read(doc))):
                with self.subTest(doc=os.path.relpath(doc, PLUGIN_ROOT), name=name):
                    self.assertIn(name, skills)

    def test_flow_names_exist(self):
        self.assert_names_exist(FLOW_NAME, SKILLS)

    def test_worktree_names_exist(self):
        self.assert_names_exist(WORKTREE_NAME, WORKTREE_SKILLS)

    def test_gate_sections_that_pr_and_revise_follow_exist(self):
        gate = read(os.path.join(SKILLS, "gate", "SKILL.md")).split("\n")
        for heading in ("## Recorded checks", "## Review Points and Open Items"):
            with self.subTest(heading=heading):
                self.assertIn(heading, gate)
            for skill in ("pr", "revise"):
                text = read(os.path.join(SKILLS, skill, "SKILL.md"))
                with self.subTest(heading=heading, skill=skill):
                    self.assertIn("`%s` section of `${CLAUDE_PLUGIN_ROOT}/skills/gate/SKILL.md`" % heading,
                                  text)

    def test_review_record_that_revise_and_next_follow_exists(self):
        review = read(os.path.join(SKILLS, "review", "SKILL.md"))
        self.assertIn("\n## Review record\n", review)
        self.assertIn("\n<!-- flow:review ", review.split("\n## Review record\n", 1)[1])
        for skill in ("revise", "next"):
            text = " ".join(read(os.path.join(SKILLS, skill, "SKILL.md")).split())
            with self.subTest(skill=skill):
                self.assertIn("`## Review record` section of `${CLAUDE_PLUGIN_ROOT}/skills/review/SKILL.md`",
                              text)

    def test_criteria_that_review_applies_exist_in_test_essentials(self):
        essentials = read(os.path.join(SKILLS, "test-essentials", "SKILL.md"))
        criteria = essentials.split("\n## 2. Criteria\n", 1)[1].split("\n## ", 1)[0]
        review = " ".join(read(os.path.join(SKILLS, "review", "SKILL.md")).split())
        self.assertIn("`## 2. Criteria` of `${CLAUDE_PLUGIN_ROOT}/skills/test-essentials/SKILL.md`",
                      review)
        for term in ("**Cases**", "**Guarded**"):
            with self.subTest(term=term):
                self.assertIn("\n%s — " % term, criteria)
                self.assertIn(term, review)

    def test_pr_template_has_both_sections_that_gate_reads(self):
        pr = read(os.path.join(SKILLS, "pr", "SKILL.md"))
        template = pr.split("```markdown\n", 1)[1].split("\n```", 1)[0].split("\n")
        for heading in ("## Review Points", "## Open Items"):
            with self.subTest(heading=heading):
                self.assertIn(heading, template)

    def test_heading_tables_match_the_registry(self):
        written = {key: (en[0], ja[0]) for key, _level, ja, en in HEADINGS}
        for skill in ("issue", "plan"):
            rows = TABLE_ROW.findall(read(os.path.join(SKILLS, skill, "SKILL.md")))
            self.assertTrue(rows, skill)
            for key, en, ja in rows:
                with self.subTest(skill=skill, key=key):
                    self.assertEqual((en, ja), written[key])


if __name__ == "__main__":
    unittest.main()
