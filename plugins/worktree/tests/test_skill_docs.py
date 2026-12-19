import glob
import os
import re
import sys
import unittest

from helpers import PLUGIN_ROOT, read

sys.path.insert(0, os.path.join(PLUGIN_ROOT, "hooks"))

from allow_scripts import SCRIPT_PATH  # noqa: E402

SKILLS = os.path.join(PLUGIN_ROOT, "skills")
DOCS = sorted(glob.glob(os.path.join(SKILLS, "*", "*.md")))
PATH_REF = re.compile(r"\$\{(CLAUDE_PLUGIN_ROOT|CLAUDE_SKILL_DIR)\}/([^\s`'\")\]:]+)")
SCRIPT_CALL = re.compile(r"python3 (\$\{(?:CLAUDE_PLUGIN_ROOT|CLAUDE_SKILL_DIR)\}/\S+\.py)")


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

    def test_a_skill_grants_exactly_the_scripts_the_hook_allows(self):
        for doc in glob.glob(os.path.join(SKILLS, "*", "SKILL.md")):
            text = read(doc)
            allowed = frontmatter(text)
            skill = os.path.relpath(os.path.dirname(doc), PLUGIN_ROOT).replace(os.sep, "/")
            for path in set(SCRIPT_CALL.findall(text)):
                rel = (path.replace("${CLAUDE_SKILL_DIR}", skill)
                       .replace("${CLAUDE_PLUGIN_ROOT}/", ""))
                with self.subTest(doc=os.path.relpath(doc, PLUGIN_ROOT), script=path):
                    self.assertEqual("Bash(python3 %s:*)" % path in allowed,
                                     bool(SCRIPT_PATH.match(rel)))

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


if __name__ == "__main__":
    unittest.main()
