import json
import unittest

from helpers import SECRET, coverage, lint, of, quotes, report_without_secret


class S1Test(unittest.TestCase):
    def test_broken_json_is_an_error(self):
        _, r = lint(self, {".claude/settings.json": '{\n  "model": \n}\n'})
        [f] = of(r, "S1")
        self.assertEqual((f["severity"], f["locations"][0]["line"]), ("error", 3))

    def test_the_line_that_does_not_parse_is_not_quoted(self):
        r = report_without_secret(self, {
            ".mcp.json": '{\n  "a": 1\n  "DB_PASS": "%s"\n}\n' % SECRET})
        [f] = of(r, "S1")
        self.assertEqual(f["locations"], [{"file": ".mcp.json", "line": 3, "quote": ""}])
        self.assertIn("Expecting ',' delimiter", f["evidence"])

    def test_a_line_with_a_trailing_comma_is_not_quoted(self):
        r = report_without_secret(self, {
            ".claude/settings.json": '{"env": {"DB_PASS": "%s",}}' % SECRET})
        self.assertEqual([f["severity"] for f in of(r, "S1")], ["warning"])

    def test_json_nested_too_deep_to_parse_is_an_error(self):
        _, r = lint(self, {".claude/settings.json": "[" * 200000})
        self.assertEqual([f["severity"] for f in of(r, "S1")], ["error"])

    def test_trailing_commas_are_a_warning(self):
        _, r = lint(self, {".mcp.json": '{"mcpServers": {},}'})
        self.assertEqual([f["severity"] for f in of(r, "S1")], ["warning"])

    def test_text_that_is_not_utf8_is_an_error(self):
        _, r = lint(self, {"CLAUDE.md": b"\xff\xfe broken\n"})
        self.assertEqual([f["locations"][0]["file"] for f in of(r, "S1")], ["CLAUDE.md"])
        self.assertEqual({f["severity"] for f in of(r, "S1")}, {"error"})

    def test_clean(self):
        _, r = lint(self, {".claude/settings.json": "{}", ".mcp.json": '{"mcpServers": {}}'})
        self.assertEqual(of(r, "S1"), [])

    def test_settings_that_are_not_utf8_skip_the_checks_that_need_them(self):
        _, r = lint(self, {".claude/settings.json": b'{"model": "\xff"}'})
        self.assertEqual(coverage(r, "P1")["reason"], ".claude/settings.json is not valid UTF-8 (S1)")

    def test_checks_that_need_a_broken_file_are_skipped(self):
        _, r = lint(self, {".claude/settings.json": "{"})
        p1 = next(c for c in r["coverage"] if c["check"] == "P1")
        self.assertEqual(p1["status"], "skipped")
        self.assertIn("did not parse (S1)", p1["reason"])


class S2Test(unittest.TestCase):
    def test_schema_problems(self):
        _, r = lint(self, {".claude/settings.json": """{
  "modell": "x",
  "cleanupPeriodDays": "thirty",
  "permissions": {"allow": ["Bsh(git status)"], "defaultMode": "sometimes"},
  "hooks": {"PreToolUs": [], "Stop": [{"matcher": "", "command": "x"}]}
}"""})
        found = {f["locations"][0]["quote"]: f["severity"] for f in of(r, "S2")}
        self.assertEqual(found["modell"], "warning")
        self.assertEqual(found["cleanupPeriodDays"], "error")
        self.assertEqual(found["permissions.allow[0]"], "warning")
        self.assertEqual(found["permissions.defaultMode"], "warning")
        self.assertEqual(found["hooks.PreToolUs"], "warning")
        self.assertIn("hooks.Stop[0].hooks", found)

    def test_a_missing_required_key_is_an_error(self):
        _, r = lint(self, {".claude/settings.json":
                           '{"hooks": {"Stop": [{"matcher": ""}]}}'})
        found = {f["locations"][0]["quote"]: f["severity"] for f in of(r, "S2")}
        self.assertEqual(found, {"hooks.Stop[0].hooks": "error"})

    def test_values_are_never_quoted(self):
        r = report_without_secret(self, {".claude/settings.json": json.dumps({
            "env": {"PIN": [SECRET]},
            "permissions": {"allow": ["DB_PASS=%s psql:*" % SECRET], "defaultMode": SECRET},
            "hooks": {"Stop": [{"hooks": [{"type": "command", "cmd": SECRET}]}]}})})
        self.assertEqual(quotes(r, "S2"), ["env.PIN", "hooks.Stop[0].hooks[0]",
                                           "permissions.allow[0]", "permissions.defaultMode"])

    def test_each_bad_item_of_a_list_is_its_own_finding(self):
        _, r = lint(self, {".claude/settings.json":
                           '{"permissions": {"allow": ["Bash()", "Read", "Bash(a"]}}'})
        self.assertEqual(quotes(r, "S2"), ["permissions.allow[0]", "permissions.allow[2]"])

    def test_paths_that_redact_alike_are_one_finding(self):
        _, r = lint(self, {".claude/settings.json": json.dumps({"extraKnownMarketplaces": {
            "sk-frontend-tools": {"source": 5}, "sk-internal-tools": {}}})})
        self.assertEqual([f["severity"] for f in of(r, "S2")], ["error"])

    def test_clean(self):
        _, r = lint(self, {".claude/settings.json": """{
  "$schema": "https://json.schemastore.org/claude-code-settings.json",
  "model": "opus",
  "permissions": {"allow": ["Bash(git status:*)", "Read", "mcp__x__y"], "deny": []},
  "hooks": {"PreToolUse": [{"matcher": "Bash",
    "hooks": [{"type": "command", "command": "./x.sh", "timeout": 5}]}]},
  "env": {"FOO": "1"}
}"""})
        self.assertEqual(of(r, "S2"), [])


class S3Test(unittest.TestCase):
    def test_problems(self):
        _, r = lint(self, {
            ".claude/skills/a/SKILL.md": "---\nname: a\ndescription: x\n",
            ".claude/agents/b.md": "---\nname: b\n---\nbody\n",
            ".claude/skills/c/SKILL.md": "---\nname: <c>\n---\n",
        })
        found = sorted((f["locations"][0]["file"], f["locations"][0]["quote"]) for f in of(r, "S3"))
        self.assertEqual(found, [(".claude/agents/b.md", "description:"),
                                 (".claude/skills/a/SKILL.md", "---"),
                                 (".claude/skills/c/SKILL.md", "name: <c>")])
        self.assertEqual({f["severity"] for f in of(r, "S3")}, {"error"})

    def test_valid_yaml_the_check_does_not_parse(self):
        _, r = lint(self, {
            ".claude/skills/a/SKILL.md": "---\ndescription: >-\n  folded\n  text\n"
                                         "allowed-tools: [Read, Grep]\nhooks:\n  PreToolUse:\n"
                                         "    - matcher: Bash\n---\nbody\n",
            ".claude/skills/b/SKILL.md": "no frontmatter at all\n",
            ".claude/agents/c.md": "---\nname: c\ndescription: |\n  multi\n---\n",
            ".claude/commands/d.md": "plain command\n",
        })
        self.assertEqual(of(r, "S3"), [])


class S4Test(unittest.TestCase):
    def test_missing_imports_and_links(self):
        _, r = lint(self, {
            "CLAUDE.md": "@docs/missing.md\nSee [guide](docs/gone.md).\n",
            "docs/keep.md": "x\n",
        })
        quotes = sorted(f["locations"][0]["quote"] for f in of(r, "S4"))
        self.assertEqual(quotes, ["@docs/missing.md", "[guide](docs/gone.md)"])
        self.assertTrue(all(f["severity"] == "error" for f in of(r, "S4")))

    def test_clean(self):
        _, r = lint(self, {
            "CLAUDE.md": "@docs/rules.md\nAsk @alice. Install @types/node.\n"
                         "`@docs/nope.md` in code. [web](https://example.com) [here](#top)\n"
                         "<!-- [old](docs/gone.md) @docs/old.md -->\n"
                         "@~/personal.md\n",
            "docs/rules.md": "[back](../CLAUDE.md)\n",
        })
        self.assertEqual(of(r, "S4"), [])

    def test_a_package_name_is_not_an_import_even_when_its_scope_is_a_directory(self):
        _, r = lint(self, {"CLAUDE.md": "Install @types/node.\n", "types/global.d.ts": "x\n"})
        self.assertEqual(of(r, "S4"), [])

    def test_imports_are_followed_into_the_scope(self):
        _, r = lint(self, {"CLAUDE.md": "@a.md\n", "a.md": "@b.md\n", "b.md": "@c.md\n"})
        self.assertIn("b.md", r["scope"]["files"])
        self.assertEqual([f["locations"][0]["quote"] for f in of(r, "S4")], ["@c.md"])

    def test_import_paths_end_at_an_unescaped_space_and_skip_quoted_and_absolute(self):
        _, r = lint(self, {"CLAUDE.md": "@docs/my\\ file.md and more\n@\"gone.md\"\n"
                                        "@/nope/x.md\n",
                           "docs/keep.md": "x\n"})
        self.assertEqual([f["locations"][0]["quote"] for f in of(r, "S4")],
                         ["@docs/my\\ file.md"])


class S5Test(unittest.TestCase):
    def test_unresolved_reference_is_info(self):
        _, r = lint(self, {"CLAUDE.md": "Run `/deploy-prod` and `/other:thing`.\n"})
        found = sorted((f["severity"], f["locations"][0]["quote"]) for f in of(r, "S5"))
        self.assertEqual(found, [("info", "/deploy-prod"), ("info", "/other:thing")])

    def test_clean(self):
        _, r = lint(self, {
            "CLAUDE.md": "Use `/release`, `/ops:check`, `/compact`, `/flow:commit`, `/tmp/x` "
                         "and `/usr`.\n",
            ".claude/skills/release/SKILL.md": "x\n",
            ".claude/commands/ops/check.md": "x\n",
            ".claude/settings.json": '{"enabledPlugins": {"flow@mach3": true}}',
        })
        self.assertEqual(of(r, "S5"), [])

    def test_a_nested_command_also_answers_to_its_file_name(self):
        _, r = lint(self, {"CLAUDE.md": "Run `/check`.\n",
                           ".claude/commands/ops/check.md": "x\n"})
        self.assertEqual(of(r, "S5"), [])


if __name__ == "__main__":
    unittest.main()
