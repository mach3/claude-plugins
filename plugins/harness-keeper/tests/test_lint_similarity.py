import unittest

from helpers import of
from helpers import lint_report as lint

PARAGRAPH = ("Run each python3 script command in this skill exactly as written, as a Bash call "
             "of its own, with no variables, pipes or redirection, because the hook allows only "
             "that form.")
VARIANT = PARAGRAPH.replace("exactly as written", "as written").replace("pipes", "pipes,")


class C13Test(unittest.TestCase):
    def test_similar_paragraphs_across_skills_are_one_info_candidate(self):
        r = lint(self, {
            ".claude/skills/a/SKILL.md": "---\nname: a\n---\n# A\n\n%s\n" % PARAGRAPH,
            ".claude/skills/b/SKILL.md": "# B\n\nIntro.\n\n%s\n" % VARIANT,
            ".claude/skills/c/references/x.md": "%s\n" % PARAGRAPH,
        })
        [f] = of(r, "C13")
        self.assertEqual((f["severity"], f["status"], f["suggestion"]["action"]),
                         ("info", "open", "merge"))
        self.assertEqual(sorted((loc["file"], loc["line"]) for loc in f["locations"]), [
            (".claude/skills/a/SKILL.md", 6), (".claude/skills/b/SKILL.md", 5),
            (".claude/skills/c/references/x.md", 1)])

    def test_clean(self):
        r = lint(self, {
            ".claude/skills/a/SKILL.md": "%s\n\n%s\n" % (PARAGRAPH, PARAGRAPH),
            ".claude/skills/b/SKILL.md": "Short line that repeats.\n",
            ".claude/skills/c/SKILL.md": "Short line that repeats.\n",
            ".claude/skills/d/SKILL.md": "A different paragraph about deployment order and the "
                                         "staging checks that must pass before production is "
                                         "touched by anyone on the team.\n",
        })
        self.assertEqual(of(r, "C13"), [])


if __name__ == "__main__":
    unittest.main()
