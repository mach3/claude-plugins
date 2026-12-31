import json
import os
import re
import unittest

from helpers import SECRET, Project, coverage, git, of, quotes, report_without_secret, write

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
        self.assertEqual(coverage(r, "M3")["status"], "ran")

    def test_an_ignored_mcp_file_still_leaves_settings_env_checked(self):
        p = project(self, {".gitignore": ".mcp.json\n.claude/harness-keeper/\n",
                           ".claude/settings.json": json.dumps(
                               {"env": {"DB_PASSWORD": "hunter2hunter2"}})})
        self.assertEqual(quotes(p.report(self), "M3"), ["env.DB_PASSWORD"])

    def test_a_broken_mcp_file_still_leaves_settings_env_checked(self):
        p = project(self, {".mcp.json": "{",
                           ".claude/settings.json": json.dumps(
                               {"env": {"DB_PASSWORD": "hunter2hunter2"}})})
        self.assertEqual(quotes(p.report(self), "M3"), ["env.DB_PASSWORD"])

    def test_a_session_that_started_before_the_change_does_not_count(self):
        p = project(self)
        t = Transcripts(p)
        for i in range(10):
            t.session("span%d" % i, record("user", p.root, stamp="2001-01-01T00:00:00Z"),
                      record("assistant", p.root))
        self.assertEqual(coverage(p.report(self), "M1")["status"], "skipped")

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

    def test_a_session_directory_that_cannot_be_searched_is_skipped(self):
        p = project(self)
        t = Transcripts(p)
        t.sessions(10)
        session = os.path.join(t.dir, "s00")
        write(os.path.join(session, "subagents", "a.jsonl"),
              record("assistant", t.cwd, tools=["mcp__idle__x", "mcp__used__x"]) + "\n")
        os.chmod(session, 0)
        self.addCleanup(os.chmod, session, 0o755)
        if os.access(session, os.X_OK):
            self.skipTest("running as a user who can read any file")
        r = p.report(self)
        self.assertEqual(coverage(r, "M1")["status"], "skipped")
        self.assertIn("cannot read", coverage(r, "M1")["reason"])
        self.assertEqual(of(r, "M1"), [])

    def test_a_subagents_directory_that_cannot_be_read_is_skipped(self):
        p = project(self)
        t = Transcripts(p)
        t.sessions(10)
        sub = os.path.join(t.dir, "s00", "subagents")
        os.makedirs(sub)
        os.chmod(sub, 0)
        self.addCleanup(os.chmod, sub, 0o755)
        if os.access(sub, os.R_OK):
            self.skipTest("running as a user who can read any file")
        r = p.report(self)
        self.assertEqual(coverage(r, "M1")["status"], "skipped")
        self.assertIn("cannot read", coverage(r, "M1")["reason"])

    def test_a_subagent_transcript_that_is_gone_when_read_is_skipped(self):
        p = project(self)
        t = Transcripts(p)
        t.sessions(10)
        sub = os.path.join(t.dir, "s00", "subagents")
        os.makedirs(sub)
        os.symlink(os.path.join(sub, "gone"), os.path.join(sub, "a.jsonl"))
        r = p.report(self)
        self.assertEqual(coverage(r, "M1")["status"], "skipped")
        self.assertIn("cannot read", coverage(r, "M1")["reason"])

    def test_sessions_without_a_subagents_directory_count(self):
        p = project(self)
        t = Transcripts(p)
        t.sessions(10)
        for i in range(10):
            os.makedirs(os.path.join(t.dir, "s%02d" % i))
        write(os.path.join(t.dir, "s01", "subagents"), "")
        r = p.report(self)
        self.assertEqual(coverage(r, "M1")["status"], "ran")
        self.assertEqual(quotes(r, "M1"), ["mcpServers.idle", "mcpServers.used"])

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
    KNOWN_TOKEN = "ghp_" + "a1B2c3D4e5F6g7H8i9J0"

    def test_literal_secrets_are_errors_and_never_shown(self):
        p = project(self, {
            ".mcp.json": json.dumps({"mcpServers": {
                "gh": {"command": "x", "env": {"GITHUB_TOKEN": self.KNOWN_TOKEN}},
                "db": {"command": "x", "env": {"DB_PASSWORD": "hunter2hunter2"},
                       "headers": {"Authorization": "Bearer " + self.KNOWN_TOKEN}}}}),
            ".claude/settings.json": json.dumps({
                "env": {"API_KEY": "abcdefgh12"},
                "permissions": {"allow": ["Bash(curl -H 'Authorization: %s':*)" % self.KNOWN_TOKEN]}}),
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
        self.assertNotIn(self.KNOWN_TOKEN, raw)
        self.assertNotIn("hunter2", raw)
        self.assertNotIn("abcdefgh12", raw)

    def test_keys_that_only_contain_a_secret_word_are_not_secrets(self):
        p = project(self, {".claude/settings.json": json.dumps({"env": {
            "CLAUDE_CODE_API_KEY_HELPER_TTL_MS": "86400000", "TOKEN_FILE": "/etc/tokenfile",
            "MAX_OUTPUT_TOKENS": "640000000"}})})
        self.assertEqual(of(p.report(self), "M3"), [])

    def test_acronyms_hyphens_and_numbered_names_are_secret_names(self):
        p = project(self, {
            ".mcp.json": json.dumps({"mcpServers": {"x": {
                "command": "x", "headers": {"X-API-Key": "abcdefgh12345678"}}}}),
            ".claude/settings.json": json.dumps({"env": {
                "AWSSecretKey": "abcdefgh12345678", "GITHUB_TOKEN2": "abcdefgh12345678",
                "PGPASSWORD": "abcdefgh12345678", "NGROK_AUTHTOKEN": "abcdefgh12345678"}})})
        self.assertEqual(quotes(p.report(self), "M3"), [
            "env.AWSSecretKey", "env.GITHUB_TOKEN2", "env.NGROK_AUTHTOKEN", "env.PGPASSWORD",
            "mcpServers.x.headers.X-API-Key"])

    def authorization(self, *values, header="Authorization"):
        p = project(self, {".mcp.json": json.dumps({"mcpServers": {
            "s%d" % i: {"command": "x", "headers": {header: v}}
            for i, v in enumerate(values)}})})
        return quotes(p.report(self), "M3")

    def test_literal_authorization_headers_are_secrets(self):
        self.assertEqual(
            self.authorization("Bearer hunter2hunter2", "GenieKey hunter2hunter2",
                               "hunter2hunter2", "Token ${K} " + self.KNOWN_TOKEN),
            ["mcpServers.s%d.headers.Authorization" % i for i in range(4)])
        self.assertEqual(self.authorization("Basic hunter2hunter2", header="proxy-authorization"),
                         ["mcpServers.s0.headers.proxy-authorization"])

    def test_authorization_headers_with_a_reference_are_not_secrets(self):
        self.assertEqual(self.authorization("GenieKey ${K}", 'Token token="${K}"',
                                            "GenieKey $TOKEN"), [])

    def test_the_default_of_a_reference_is_a_literal(self):
        r = report_without_secret(self, {".mcp.json": json.dumps({"mcpServers": {"x": {
            "command": "x",
            "env": {"API_TOKEN": "${T:-%s}" % SECRET, "OTHER": "${T:-ghp_abcdefghijklmnop1234}",
                    "A_TOKEN": "${T:-}", "B_TOKEN": "${T:-${FALLBACK_TOKEN}}",
                    "URL": "${URL:-http://localhost:3000}"},
            "headers": {"Authorization": "Bearer ${T:-%s}" % SECRET,
                        "Proxy-Authorization": "GenieKey ${T:-}"}}}})})
        self.assertEqual(sorted(quotes(r, "M3")),
                         ["mcpServers.x.env.API_TOKEN", "mcpServers.x.env.OTHER",
                          "mcpServers.x.headers.Authorization"])

    def test_a_literal_secret_in_local_settings_is_a_warning(self):
        files = {".claude/settings.local.json": json.dumps({"env": {"DB_PASSWORD": SECRET}})}
        self.assertEqual(project(self, files).lint()[0], 0)
        [f] = of(report_without_secret(self, files), "M3")
        self.assertEqual((f["severity"], f["locations"][0]["quote"]),
                         ("warning", "env.DB_PASSWORD"))

    def test_a_path_or_directory_of_a_key_is_not_a_secret(self):
        p = project(self, {".claude/settings.json": json.dumps({"env": {
            "SSH_PRIVATE_KEY_PATH": "/opt/keys/deploy", "TOKEN_DIR": "/opt/tokens/here"}})})
        self.assertEqual(of(p.report(self), "M3"), [])

    def test_a_broken_settings_file_still_leaves_mcp_checked(self):
        p = project(self, {".claude/settings.json": "{", ".mcp.json": json.dumps(
            {"mcpServers": {"x": {"command": "x", "env": {"API_TOKEN": "abcdefgh12345678"}}}})})
        self.assertEqual(quotes(p.report(self), "M3"), ["mcpServers.x.env.API_TOKEN"])

    def test_access_private_and_api_keys_are_secrets(self):
        p = project(self, {".claude/settings.json": json.dumps({"env": {
            "S3_ACCESS_KEY": "abcdefgh12345678", "SSH_PRIVATE_KEY": "abcdefgh12345678",
            "OPENAI_APIKEY": "abcdefgh12345678"}})})
        self.assertEqual(quotes(p.report(self), "M3"),
                         ["env.OPENAI_APIKEY", "env.S3_ACCESS_KEY", "env.SSH_PRIVATE_KEY"])

    def test_a_secret_word_anywhere_in_the_key_counts(self):
        p = project(self, {".claude/settings.json": json.dumps({"env": {
            "SECRET_KEY_BASE": "abcdefgh12345678", "DB_PASSWORD_PROD": "abcdefgh12345678",
            "secretKey": "abcdefgh12345678"}})})
        self.assertEqual(quotes(p.report(self), "M3"),
                         ["env.DB_PASSWORD_PROD", "env.SECRET_KEY_BASE", "env.secretKey"])

    def test_clean(self):
        p = project(self, {".mcp.json": json.dumps({"mcpServers": {"gh": {
            "command": "x", "env": {"GITHUB_TOKEN": "${GITHUB_TOKEN}", "MODE": "readonly"},
            "headers": {"Authorization": "Bearer ${TOKEN}"}}}})})
        self.assertEqual(of(p.report(self), "M3"), [])


if __name__ == "__main__":
    unittest.main()
