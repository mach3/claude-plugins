import json
import unittest

from helpers import SECRET, Project, coverage, git, of, quotes, report_without_secret
from helpers import lint_report as lint


def settings(**data):
    return json.dumps(data)


def hook(command, matcher=None, **extra):
    group = {"hooks": [dict({"type": "command", "command": command}, **extra)]}
    if matcher is not None:
        group["matcher"] = matcher
    return group


class P1Test(unittest.TestCase):
    def test_broad_allows(self):
        r = lint(self, {".claude/settings.json": settings(permissions={
            "allow": ["Bash", "Bash(python3:*)", "Bash(curl *)", "Bash(node*)", "WebFetch"],
            "defaultMode": "bypassPermissions"})})
        self.assertEqual(quotes(r, "P1"), [
            "permissions.allow: Bash", "permissions.allow: Bash(curl *)",
            "permissions.allow: Bash(node*)", "permissions.allow: Bash(python3:*)",
            "permissions.allow: WebFetch", "permissions.defaultMode: bypassPermissions"])
        self.assertEqual({f["severity"] for f in of(r, "P1")}, {"warning"})

    def test_clean(self):
        r = lint(self, {".claude/settings.json": settings(permissions={
            "allow": ["Bash(git status:*)", "Bash(python3 scripts/x.py:*)",
                      "WebFetch(domain:example.com)", "Read"],
            "deny": ["Bash"]})})
        self.assertEqual(of(r, "P1"), [])


class P2Test(unittest.TestCase):
    def test_duplicates_covered_and_conflicting_rules(self):
        r = lint(self, {
            ".claude/settings.json": settings(permissions={
                "allow": ["Bash(npm:*)", "Bash(npm run build)", "Bash(rm:*)", "Bash(npm:*)"],
                "deny": ["Bash(rm:*)"]}),
        })
        titles = sorted(f["title"] for f in of(r, "P2"))
        self.assertEqual(titles, ["Allow rule is covered by a broader one",
                                  "Permission rule is duplicated",
                                  "Rule is both allowed and restricted"])
        self.assertEqual({f["severity"] for f in of(r, "P2")}, {"warning"})

    def test_across_files_only_conflicts_count(self):
        r = lint(self, {
            ".claude/settings.json": settings(permissions={
                "allow": ["Bash(npm run test:*)", "Bash(git push:*)", "Bash(ls)"]}),
            ".claude/settings.local.json": settings(permissions={
                "allow": ["Bash(npm:*)", "Bash(ls)"], "deny": ["Bash(git push:*)"]}),
        })
        self.assertEqual([f["title"] for f in of(r, "P2")], ["Rule is both allowed and restricted"])

    def test_rules_that_allow_the_same_commands_are_duplicates(self):
        r = lint(self, {".claude/settings.json": settings(permissions={
            "allow": ["Bash(npm:*)", "Bash(npm *)"]})})
        self.assertEqual([f["title"] for f in of(r, "P2")], ["Permission rule is duplicated"])

    def test_a_word_prefix_does_not_cover_the_same_plain_prefix(self):
        r = lint(self, {".claude/settings.json": settings(permissions={
            "allow": ["Bash(npm:*)", "Bash(npm*)"]})})
        self.assertEqual([f["title"] for f in of(r, "P2")],
                         ["Allow rule is covered by a broader one"])

    def test_clean(self):
        r = lint(self, {".claude/settings.json": settings(permissions={
            "allow": ["Bash(npm:*)", "Bash(npm-check:*)", "Bash(git status)"],
            "deny": ["Bash(git push:*)"]})})
        self.assertEqual(of(r, "P2"), [])

    def test_path_globs_are_not_prefixes(self):
        r = lint(self, {".claude/settings.json": settings(permissions={
            "allow": ["Read(./src/*)", "Read(./src/**)"]})})
        self.assertEqual(of(r, "P2"), [])

    def test_a_star_without_a_space_is_a_plain_prefix(self):
        r = lint(self, {".claude/settings.json": settings(permissions={
            "allow": ["Bash(npm*)", "Bash(npm-check:*)"]})})
        self.assertEqual([f["title"] for f in of(r, "P2")],
                         ["Allow rule is covered by a broader one"])


class P5Test(unittest.TestCase):
    def test_tracked_local_settings_are_an_error(self):
        p = Project({".claude/settings.local.json": "{}"})
        self.addCleanup(p.close)
        git(p.root, "add", "-f", ".claude/settings.local.json")
        git(p.root, "commit", "-q", "-m", "track")
        [f] = of(p.report(self), "P5")
        self.assertEqual(f["severity"], "error")

    def test_clean(self):
        r = lint(self, {".claude/settings.local.json": "{}"})
        self.assertEqual(of(r, "P5"), [])
        self.assertEqual(coverage(r, "P5")["status"], "ran")


class P6Test(unittest.TestCase):
    def test_personal_paths_in_shared_files(self):
        r = lint(self, {
            ".claude/settings.json": settings(env={"TOOL": "/Users/alice/bin/tool"}),
            ".mcp.json": json.dumps({"mcpServers": {"x": {"command": "/home/bob/x"}}}),
        })
        self.assertEqual(quotes(r, "P6"), ["env.TOOL", "mcpServers.x.command"])
        self.assertEqual({f["severity"] for f in of(r, "P6")}, {"warning"})

    def test_only_the_place_of_a_personal_path_is_shown(self):
        r = report_without_secret(self, {".mcp.json": json.dumps({"mcpServers": {"x": {
            "command": "x", "args": ["sqlite:/Users/alice?password=%s&tmp=/tmp/" % SECRET, "-v",
                                     "/Users/alice/b"]}}})})
        self.assertEqual(quotes(r, "P6"), ["mcpServers.x.args[0]", "mcpServers.x.args[2]"])

    def test_clean(self):
        r = lint(self, {
            ".claude/settings.json": settings(env={"TOOL": "$CLAUDE_PROJECT_DIR/bin/tool"}),
            ".claude/settings.local.json": settings(env={"TOOL": "/Users/alice/bin/tool"}),
        })
        self.assertEqual(of(r, "P6"), [])


class P7Test(unittest.TestCase):
    def test_missing_scripts_and_bad_matchers(self):
        r = lint(self, {".claude/settings.json": settings(hooks={
            "PreToolUse": [hook("$CLAUDE_PROJECT_DIR/.claude/hooks/gone.sh", "Bash"),
                           hook("python3 .claude/hooks/gone.py", "(?<name>x")],
            "PostToolUse": [hook("$CLAUDE_PROJECT_DIR/.claude/hooks/gone.sh")],
            "Stop": [hook("node", args=["${CLAUDE_PROJECT_DIR}/gone.js"])],
        })})
        found = sorted((f["severity"], f["locations"][0]["quote"]) for f in of(r, "P7"))
        self.assertEqual(found, [
            ("error", "hooks.PostToolUse: $CLAUDE_PROJECT_DIR/.claude/hooks/gone.sh"),
            ("error", "hooks.PreToolUse: $CLAUDE_PROJECT_DIR/.claude/hooks/gone.sh"),
            ("error", "hooks.PreToolUse: python3 .claude/hooks/gone.py"),
            ("error", "hooks.Stop: node ${CLAUDE_PROJECT_DIR}/gone.js"),
            ("warning", "hooks.PreToolUse.matcher: (?<name>x"),
        ])

    def test_long_commands_that_share_a_prefix_are_separate_findings(self):
        prefix = "python3 " + "a/" * 70
        r = lint(self, {".claude/settings.json": json.dumps({"hooks": {"Stop": [{"hooks": [
            {"type": "command", "command": prefix + "one.py"},
            {"type": "command", "command": prefix + "two.py"}]}]}})})
        self.assertEqual(quotes(r, "P7"), ["hooks.Stop: %sone.py" % prefix,
                                           "hooks.Stop: %stwo.py" % prefix])

    def test_matchers_that_quote_alike_are_one_finding(self):
        r = lint(self, {".claude/settings.json": json.dumps({"hooks": {"PreToolUse": [
            {"matcher": "a (", "hooks": []}, {"matcher": "a  (", "hooks": []}]}})})
        self.assertEqual(len(of(r, "P7")), 1)

    def test_clean(self):
        r = lint(self, {
            ".claude/hooks/ok.sh": "#!/bin/sh\n",
            ".claude/settings.json": settings(hooks={"PreToolUse": [
                hook('"$CLAUDE_PROJECT_DIR"/.claude/hooks/ok.sh', "*"),
                hook("bash -c './missing.sh'", ""),
                hook("~/.claude/hooks/x.sh", "Edit|Write"),
                hook("FOO=1 ./missing.sh", "mcp__.*"),
                hook("python3 -m pkg.hook"),
                hook("cd $CLAUDE_PROJECT_DIR && ./missing.sh"),
                hook("jq .", "Bash, Read"),
                {"hooks": [{"type": "prompt", "prompt": "x"}]},
            ]}),
        })
        self.assertEqual(of(r, "P7"), [])


if __name__ == "__main__":
    unittest.main()
