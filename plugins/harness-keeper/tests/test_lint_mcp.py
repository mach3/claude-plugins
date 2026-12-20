import json
import os
import re
import unittest

from helpers import Project, coverage, git, of

MCP = json.dumps({"mcpServers": {"used": {"command": "u"}, "idle": {"command": "i"},
                                  "off": {"command": "o"}}})
SETTINGS = json.dumps({"disabledMcpjsonServers": ["off"]})


def record(kind, cwd, stamp="2099-01-01T00:00:00Z", tools=()):
    data = {"type": kind, "cwd": cwd, "timestamp": stamp}
    if kind == "assistant":
        data["message"] = {"content": [{"type": "tool_use", "name": t} for t in tools]}
    else:
        data["content"] = [{"type": "tool_use", "name": t} for t in tools]
    return json.dumps(data)


class Transcripts:
    def __init__(self, project, cwd=None):
        self.project = project
        cwd = cwd or project.root
        self.dir = os.path.join(project.config, "projects", re.sub(r"[^A-Za-z0-9]", "-", cwd))
        os.makedirs(self.dir, exist_ok=True)
        self.cwd = cwd

    def session(self, name, *lines):
        with open(os.path.join(self.dir, name + ".jsonl"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

    def sessions(self, count, *lines):
        for i in range(count):
            self.session("s%02d" % i, record("user", self.cwd), *lines)


def project(test, files=None):
    p = Project(dict({".mcp.json": MCP, ".claude/settings.json": SETTINGS}, **(files or {})))
    test.addCleanup(p.close)
    return p


class M1Test(unittest.TestCase):
    def test_unused_server_is_a_warning(self):
        p = project(self)
        t = Transcripts(p)
        t.sessions(10)
        t.session("call", record("assistant", t.cwd, tools=["mcp__used__run"]))
        t.session("noise", record("attachment", t.cwd, tools=["mcp__idle__run"]))
        r = p.report(self)
        self.assertEqual([f["locations"][0]["quote"] for f in of(r, "M1")], ["mcpServers.idle"])
        self.assertEqual(of(r, "M1")[0]["severity"], "warning")
        self.assertEqual(r["scope"]["transcripts"]["sessions"], 12)
        self.assertIn("12 sessions", of(r, "M1")[0]["evidence"])

    def test_subagent_calls_count(self):
        p = project(self)
        t = Transcripts(p)
        t.sessions(10)
        sub = os.path.join(t.dir, "s00", "subagents")
        os.makedirs(sub)
        with open(os.path.join(sub, "a.jsonl"), "w", encoding="utf-8") as f:
            f.write(record("assistant", t.cwd, tools=["mcp__idle__x", "mcp__used__x"]) + "\n")
        r = p.report(self)
        self.assertEqual(of(r, "M1"), [])
        self.assertEqual(coverage(r, "M1")["status"], "ran")

    def test_too_few_sessions_is_skipped(self):
        p = project(self)
        Transcripts(p).sessions(9)
        r = p.report(self)
        c = coverage(r, "M1")
        self.assertEqual(c["status"], "skipped")
        self.assertIn("only 9 local sessions", c["reason"])
        self.assertEqual(of(r, "M1"), [])

    def test_sessions_before_the_last_change_do_not_count(self):
        p = project(self)
        t = Transcripts(p)
        for i in range(10):
            t.session("old%d" % i, record("user", p.root, stamp="2001-01-01T00:00:00Z"))
        self.assertEqual(coverage(p.report(self), "M1")["status"], "skipped")

    def test_an_uncommitted_edit_restarts_the_count(self):
        p = project(self)
        Transcripts(p).sessions(10)
        p.write(".mcp.json", MCP.replace('"idle"', '"fresh"'))
        later = 4102444800
        os.utime(p.path(".mcp.json"), (later, later))
        r = p.report(self)
        self.assertEqual(coverage(r, "M1")["status"], "skipped")
        self.assertEqual(of(r, "M1"), [])

    def test_a_recreated_untracked_file_restarts_the_count(self):
        p = project(self)
        git(p.root, "rm", "-q", "--cached", ".mcp.json")
        git(p.root, "commit", "-q", "-m", "untrack")
        Transcripts(p).sessions(10)
        later = 4102444800
        os.utime(p.path(".mcp.json"), (later, later))
        self.assertEqual(coverage(p.report(self), "M1")["status"], "skipped")

    def test_an_ignored_mcp_file_skips_the_server_checks(self):
        p = project(self, {".gitignore": ".mcp.json\n.claude/harness-keeper/\n",
                           ".claude/settings.json": json.dumps(
                               {"enabledMcpjsonServers": ["used"]})})
        r = p.report(self)
        self.assertEqual(of(r, "M2"), [])
        self.assertEqual(coverage(r, "M2")["status"], "skipped")

    def test_sessions_of_other_directories_do_not_count(self):
        p = project(self)
        Transcripts(p, cwd=p.root + "-other").sessions(10)
        self.assertEqual(coverage(p.report(self), "M1")["status"], "skipped")

    def test_unreadable_transcripts_are_skipped(self):
        p = project(self)
        t = Transcripts(p)
        t.sessions(12)
        os.chmod(os.path.join(t.dir, "s00.jsonl"), 0)
        self.addCleanup(os.chmod, os.path.join(t.dir, "s00.jsonl"), 0o644)
        if os.access(os.path.join(t.dir, "s00.jsonl"), os.R_OK):
            self.skipTest("running as a user who can read any file")
        r = p.report(self)
        self.assertEqual(coverage(r, "M1")["status"], "skipped")
        self.assertIn("cannot read", coverage(r, "M1")["reason"])
        self.assertEqual(of(r, "M1"), [])

    def test_no_transcripts_is_skipped(self):
        r = project(self).report(self)
        self.assertEqual(coverage(r, "M1")["status"], "skipped")
        self.assertIsNone(r["scope"]["transcripts"])

    def test_no_servers_runs_clean(self):
        p = Project({"CLAUDE.md": "x\n"})
        self.addCleanup(p.close)
        r = p.report(self)
        self.assertEqual(coverage(r, "M1")["status"], "ran")


class M2Test(unittest.TestCase):
    def test_disabled_and_stale_names(self):
        p = project(self, {".claude/settings.json": json.dumps(
            {"disabledMcpjsonServers": ["off"], "enabledMcpjsonServers": ["gone"]})})
        r = p.report(self)
        quotes = sorted(loc["quote"] for f in of(r, "M2") for loc in f["locations"])
        self.assertEqual(quotes, ["disabledMcpjsonServers: off", "enabledMcpjsonServers: gone",
                                  "mcpServers.off"])
        self.assertEqual({f["severity"] for f in of(r, "M2")}, {"warning"})

    def test_clean(self):
        p = project(self, {".claude/settings.json": json.dumps(
            {"enabledMcpjsonServers": ["used"]})})
        self.assertEqual(of(p.report(self), "M2"), [])


class M3Test(unittest.TestCase):
    SECRET = "ghp_" + "a1B2c3D4e5F6g7H8i9J0"

    def test_literal_secrets_are_errors_and_never_shown(self):
        p = project(self, {
            ".mcp.json": json.dumps({"mcpServers": {
                "gh": {"command": "x", "env": {"GITHUB_TOKEN": self.SECRET}},
                "db": {"command": "x", "env": {"DB_PASSWORD": "hunter2hunter2"},
                       "headers": {"Authorization": "Bearer " + self.SECRET}}}}),
            ".claude/settings.json": json.dumps({
                "env": {"API_KEY": "abcdefgh12"},
                "permissions": {"allow": ["Bash(curl -H 'Authorization: %s':*)" % self.SECRET]}}),
        })
        code, out, _ = p.lint()
        self.assertEqual(code, 1)
        with open(out["json"], encoding="utf-8") as f:
            r = json.load(f)
        raw = json.dumps(r)
        with open(out["markdown"], encoding="utf-8") as f:
            raw += f.read()
        self.assertEqual(sorted(f["locations"][0]["quote"] for f in of(r, "M3")), [
            "env.API_KEY", "mcpServers.db.env.DB_PASSWORD", "mcpServers.db.headers.Authorization",
            "mcpServers.gh.env.GITHUB_TOKEN"])
        self.assertEqual({f["severity"] for f in of(r, "M3")}, {"error"})
        self.assertNotIn(self.SECRET, raw)
        self.assertNotIn("hunter2", raw)
        self.assertNotIn("abcdefgh12", raw)

    def test_clean(self):
        p = project(self, {".mcp.json": json.dumps({"mcpServers": {"gh": {
            "command": "x", "env": {"GITHUB_TOKEN": "${GITHUB_TOKEN}", "MODE": "readonly"},
            "headers": {"Authorization": "Bearer ${TOKEN}"}}}})})
        self.assertEqual(of(p.report(self), "M3"), [])


if __name__ == "__main__":
    unittest.main()
