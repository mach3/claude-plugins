import os
import re
import unittest

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH_REF = re.compile(r"\$\{(CLAUDE_PLUGIN_ROOT|CLAUDE_SKILL_DIR)\}/([^\s`'\")\]:]+)")
BANNED = re.compile(r"~/\.claude/skills/|/split-commit|(?<![\w:/])/commit\b")


def plugin_files():
    for folder, dirs, names in os.walk(PLUGIN_ROOT):
        dirs[:] = [d for d in dirs if d != "tests"]
        for name in names:
            if name != ".DS_Store":
                yield os.path.join(folder, name)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def rel(path):
    return os.path.relpath(path, PLUGIN_ROOT)


class SkillDocsTest(unittest.TestCase):
    def test_referenced_paths_exist(self):
        found = 0
        for doc in plugin_files():
            if os.path.basename(doc) != "SKILL.md":
                continue
            for var, target in PATH_REF.findall(read(doc)):
                found += 1
                base = PLUGIN_ROOT if var == "CLAUDE_PLUGIN_ROOT" else os.path.dirname(doc)
                with self.subTest(doc=rel(doc), path=target):
                    self.assertTrue(os.path.isfile(os.path.join(base, target.rstrip(".,;"))))
        self.assertGreater(found, 0)

    def test_reference_files_use_no_path_variable(self):
        docs = [f for f in plugin_files() if os.sep + "references" + os.sep in f]
        self.assertTrue(docs)
        for doc in docs:
            with self.subTest(doc=rel(doc)):
                self.assertNotIn("${CLAUDE_", read(doc))

    def test_no_personal_paths_or_skills(self):
        for doc in plugin_files():
            with self.subTest(doc=rel(doc)):
                self.assertNotRegex(read(doc), BANNED)


if __name__ == "__main__":
    unittest.main()
