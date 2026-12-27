import glob
import os
import re
import sys
import unittest

from helpers import PLUGIN_ROOT, read, script

sys.path.insert(0, script("hooks"))
sys.path.insert(0, script("scripts"))

import spec_doc  # noqa: E402
from allow_scripts import SCRIPT_PATH  # noqa: E402

SKILLS = sorted(glob.glob(script("skills", "*", "SKILL.md")))
DOCS = sorted(glob.glob(script("skills", "*", "*.md"))) + [script("agents", "verifier.md")]
PATH_REF = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}/([^\s`'\")\]:]+)")
SCRIPT_CALL = re.compile(r"^python3 (\$\{CLAUDE_PLUGIN_ROOT\}/(\S+\.py)) (.+)$", re.M)


def name(path):
    return os.path.relpath(path, PLUGIN_ROOT)


class SkillDocsTest(unittest.TestCase):
    def test_referenced_paths_exist(self):
        for doc in DOCS:
            for rel in PATH_REF.findall(read(doc)):
                with self.subTest(doc=name(doc), path=rel):
                    self.assertTrue(os.path.exists(script(rel)))

    def test_a_skill_grants_the_scripts_it_calls_and_the_hook_allows_them(self):
        for doc in SKILLS:
            text = read(doc)
            frontmatter = text.split("\n---\n")[0]
            calls = {(path, rel) for path, rel, _ in SCRIPT_CALL.findall(text)}
            self.assertTrue(calls)
            for path, rel in calls:
                with self.subTest(doc=name(doc), script=rel):
                    self.assertIn("Bash(python3 %s:*)" % path, frontmatter)
                    self.assertRegex(rel, SCRIPT_PATH)

    def test_script_calls_are_plain_commands_the_script_has(self):
        for doc in SKILLS:
            text = read(doc)
            self.assertIn("as a Bash call of its own", text)
            for _, _, arguments in SCRIPT_CALL.findall(text):
                with self.subTest(doc=name(doc), arguments=arguments):
                    plain = re.sub(r"<[^<>]*>(\.\.\.)?", "", arguments)
                    self.assertNotRegex(plain, r"[;&|<>\\`]|\$\(")
                    self.assertIn("spec_doc.py %s" % arguments.split()[0], spec_doc.__doc__)

    def test_the_format_names_every_section_topic_and_field(self):
        text = read(script("skills", "clarify", "format.md"))
        fields = {field for table in (spec_doc.REQUIRED, spec_doc.OPTIONAL,
                                      spec_doc.DECISION_FIELDS, spec_doc.SECTION_FIELDS)
                  for names in table.values() for field in names}
        words = (["`%s`" % key for key in list(spec_doc.SECTIONS) + list(spec_doc.TOPICS)]
                 + ["`%s`" % kind for kind in spec_doc.KINDS]
                 + ["`%s:" % field for field in fields])
        for word in words:
            with self.subTest(word=word):
                self.assertIn(word, text)

    def test_the_example_in_the_format_parses(self):
        text = read(script("skills", "clarify", "format.md"))
        example = re.search(r"````markdown\n(.*?)\n````", text, re.S).group(1)
        doc = spec_doc.Document(example)
        self.assertEqual(doc.problems, [])
        item = doc.items[0]
        required = spec_doc.REQUIRED["B"] + spec_doc.SECTION_FIELDS["operations"]
        self.assertEqual([f for f in required if item.get(f) is None], [])


if __name__ == "__main__":
    unittest.main()
