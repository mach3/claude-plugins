import json
import os
import subprocess
import sys
import unittest
from unittest import mock

from helpers import PLUGIN_ROOT, Project, coverage, script

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(script("scripts", "lint.py")))

import lint  # noqa: E402
import report  # noqa: E402
from lint_checks import REGISTRY  # noqa: E402

CHECKS = ["S1", "S2", "S3", "S4", "S5", "D1", "D2", "D3", "P1", "P2", "P5", "P6", "P7",
          "M1", "M2", "M3", "C13"]
BROKEN = {".claude/settings.json": "{"}


def tree(*roots):
    out = {}
    for top in roots:
        for dirpath, _, filenames in os.walk(top):
            if "/.git" in dirpath.replace(os.sep, "/") + "/":
                continue
            for name in filenames:
                path = os.path.join(dirpath, name)
                with open(path, "rb") as f:
                    out[path] = f.read()
    return out


class LintRunTest(unittest.TestCase):
    def test_writes_a_report_that_lists_every_check(self):
        p = Project({"CLAUDE.md": "# Project\n"})
        self.addCleanup(p.close)
        code, out, err = p.lint()
        self.assertEqual(code, 0, err)
        self.assertTrue(out["json"].startswith(p.path(".claude/harness-keeper/reports/")))
        self.assertTrue(os.path.isfile(out["markdown"]))
        self.assertEqual(out["counts"], {"error": 0, "warning": 0, "info": 0})
        with open(out["json"], encoding="utf-8") as f:
            r = json.load(f)
        self.assertEqual([c["check"] for c in r["coverage"]], CHECKS)
        self.assertEqual(r["producer"], "lint")
        self.assertEqual(r["scope"]["files"], ["CLAUDE.md"])

    def test_exit_1_exactly_when_there_is_an_error(self):
        p = Project(BROKEN)
        self.addCleanup(p.close)
        code, out, _ = p.lint()
        self.assertEqual(code, 1)
        self.assertGreater(out["counts"]["error"], 0)

    def test_arguments_are_a_usage_error(self):
        p = Project()
        self.addCleanup(p.close)
        code, out, err = p.lint("--fix")
        self.assertEqual((code, out), (2, None))
        self.assertIn("no arguments", err)

    def test_refuses_the_user_config_directory(self):
        p = Project({".claude/settings.json": "{}"}, in_git=False)
        self.addCleanup(p.close)
        code, out, err = p.lint(env=p.env(CLAUDE_CONFIG_DIR=p.path(".claude")))
        self.assertEqual((code, out), (2, None))
        self.assertIn("config directory", err)
        self.assertFalse(os.path.exists(p.path(".claude/harness-keeper")))

    def test_an_unreadable_file_is_skipped_and_the_rest_is_linted(self):
        p = Project({"CLAUDE.md": "# Project\n", ".claude/rules/x.md": "x\n"})
        self.addCleanup(p.close)
        os.chmod(p.path(".claude/rules/x.md"), 0)
        self.addCleanup(os.chmod, p.path(".claude/rules/x.md"), 0o644)
        code, out, err = p.lint()
        self.assertEqual(code, 0, err)
        with open(out["json"], encoding="utf-8") as f:
            r = json.load(f)
        self.assertEqual(r["scope"]["files"], ["CLAUDE.md"])
        self.assertEqual([s["path"] for s in r["scope"]["skipped"]], [".claude/rules/x.md"])

    def test_a_report_that_cannot_be_written_exits_2(self):
        p = Project({"CLAUDE.md": "# Project\n", ".claude/harness-keeper": "not a directory\n"},
                    commit=False)
        self.addCleanup(p.close)
        code, out, err = p.lint()
        self.assertEqual((code, out), (2, None))
        self.assertIn("cannot write the report", err)

    def test_writes_nothing_outside_the_reports_directory(self):
        p = Project({"CLAUDE.md": "Run `npm run build`.\n", "package.json": "{}",
                     ".claude/settings.json": '{"hooks": {}}'})
        self.addCleanup(p.close)
        before = tree(p.root, PLUGIN_ROOT, p.config)
        p.lint()
        after = tree(p.root, PLUGIN_ROOT, p.config)
        reports = p.path(".claude/harness-keeper/reports") + os.sep
        self.assertEqual({k: v for k, v in after.items() if not k.startswith(reports)}, before)
        self.assertTrue(any(k.startswith(reports) for k in after))

    def test_runs_no_command_but_git(self):
        p = Project({"CLAUDE.md": "Run `make build` and `npm run test`.\n",
                     "Makefile": "build:\n\ttrue\n", "package.json": '{"scripts": {}}',
                     ".mcp.json": '{"mcpServers": {"x": {"command": "x"}}}',
                     ".claude/settings.json":
                         '{"hooks": {"Stop": [{"hooks": [{"type": "command", '
                         '"command": "./hook.sh"}]}]}}'})
        self.addCleanup(p.close)
        real = subprocess.run
        commands = []

        def spy(argv, *args, **kwargs):
            commands.append(argv)
            return real(argv, *args, **kwargs)

        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": p.config}), \
                mock.patch("subprocess.run", side_effect=spy), \
                mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            code = lint.main([], cwd=p.root)
        self.assertIn(code, (0, 1))
        self.assertTrue(commands)
        self.assertEqual({argv[0] for argv in commands}, {"git"})

    def test_outside_git_reads_only_the_root(self):
        p = Project({"CLAUDE.md": "x\n", "sub/CLAUDE.md": "x\n", ".claude/rules/a.md": "x\n"},
                    in_git=False)
        self.addCleanup(p.close)
        r = p.report(self)
        self.assertEqual(r["scope"]["files"], [".claude/rules/a.md", "CLAUDE.md"])
        self.assertFalse(r["scope"]["in_git"])
        self.assertEqual(coverage(r, "P5")["status"], "skipped")

    def test_a_crashing_check_is_skipped_and_the_others_run(self):
        p = Project({"CLAUDE.md": "x\n"})
        self.addCleanup(p.close)

        def boom(harness):
            raise KeyError("x")

        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": p.config}), \
                mock.patch.object(lint, "REGISTRY", [("S1", boom)] + REGISTRY[1:]), \
                mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            code = lint.main([], cwd=p.root)
        self.assertEqual(code, 0)
        found = report.latest_report(cwd=p.root)
        with open(found["json"], encoding="utf-8") as f:
            r = json.load(f)
        self.assertEqual(coverage(r, "S1")["status"], "skipped")
        self.assertIn("crashed: KeyError", coverage(r, "S1")["reason"])
        self.assertEqual(coverage(r, "S2")["status"], "ran")


class HarnessSetTest(unittest.TestCase):
    def test_project_layer_files(self):
        p = Project({
            "CLAUDE.md": "@docs/rules.md\n",
            "docs/rules.md": "rules\n",
            "pkg/CLAUDE.md": "x\n",
            "pkg/.claude/skills/a/SKILL.md": "x\n",
            "pkg/.claude/settings.json": "{}",
            "AGENTS.md": "x\n",
            ".mcp.json": "{}",
            ".claude/skills/b/SKILL.md": "x\n",
            ".claude/hooks/x.sh": "#!/bin/sh\n",
            ".claude/harness-keeper/notes.md": "x\n",
            "README.md": "x\n",
            ".claude/settings.local.json": "{}",
        })
        self.addCleanup(p.close)
        r = p.report(self)
        self.assertEqual(r["scope"]["files"], [
            ".claude/hooks/x.sh", ".claude/settings.local.json", ".claude/skills/b/SKILL.md",
            ".mcp.json", "AGENTS.md", "CLAUDE.md", "docs/rules.md", "pkg/.claude/skills/a/SKILL.md",
            "pkg/CLAUDE.md"])

    def test_a_symlink_out_of_the_root_is_skipped(self):
        p = Project({"CLAUDE.md": "x\n"}, commit=False)
        self.addCleanup(p.close)
        outside = os.path.join(os.path.dirname(p.root), "outside.md")
        with open(outside, "w", encoding="utf-8") as f:
            f.write("secret\n")
        os.makedirs(p.path(".claude/rules"))
        os.symlink(outside, p.path(".claude/rules/link.md"))
        r = p.report(self)
        self.assertNotIn(".claude/rules/link.md", r["scope"]["files"])
        self.assertEqual(r["scope"]["skipped"],
                         [{"path": ".claude/rules/link.md", "reason": "it resolves outside the root"}])


if __name__ == "__main__":
    unittest.main()
