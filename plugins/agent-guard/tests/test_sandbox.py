"""Tests for the check that denies calls kept inside the sandbox (sandbox.py)."""
import os
import tempfile
import time
import unittest
from unittest import mock

from helpers import RepoTestCase, run_git, write_settings
from agent_guard import git_push
from agent_guard.config import Config, load_config
from agent_guard.engine import evaluate
from agent_guard.sandbox import load_settings

EXCLUDED = ["gh *", "playwright-cli *", "date"]
RULE_ID = "sandbox.excluded-command"


class SettingsDirs:
    """Points the check at empty project and user directories, so the developer's own settings are never read."""

    def use_settings_dirs(self, project=None):
        tmp = tempfile.TemporaryDirectory(prefix="agent-guard-")
        self.addCleanup(tmp.cleanup)
        root = os.path.realpath(tmp.name)
        self.project = project or os.path.join(root, "project")
        self.user = os.path.join(root, "user")
        os.makedirs(self.project, exist_ok=True)
        os.makedirs(self.user)
        patch = mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": self.project, "CLAUDE_CONFIG_DIR": self.user})
        patch.start()
        self.addCleanup(patch.stop)
        git_push.start_budget()

    def write_project(self, sandbox, name="settings.local.json"):
        write_settings(os.path.join(self.project, ".claude"), name, sandbox)


class CheckTestCase(SettingsDirs, unittest.TestCase):
    def setUp(self):
        self.use_settings_dirs()
        self.write_project({"enabled": True, "excludedCommands": EXCLUDED})
        self.config = Config(sandbox_commands=["gh", "playwright-cli"])

    def reason(self, command, config=None, **kwargs):
        result = evaluate(command, self.project, config or self.config, **kwargs)
        if result is None or RULE_ID not in result.reason:
            return None
        self.assertEqual(result.decision, "deny")
        return result.reason

    def assertDenied(self, commands):
        for command in commands:
            with self.subTest(command=command):
                self.assertIsNotNone(self.reason(command))

    def assertNotDenied(self, commands, **kwargs):
        for command in commands:
            with self.subTest(command=command):
                self.assertIsNone(self.reason(command, **kwargs))


class MeasuredFormsTest(CheckTestCase):
    """The forms measured on Claude Code 2.1.357."""

    def test_forms_that_leave_the_sandbox(self):
        self.assertNotDenied([
            "gh pr list", "gh api x 2>&1", "gh api x >&2", "gh api x && gh api y", "gh api x || gh api y",
            "gh api x; gh api y", "gh api x | gh api y", "gh api x & gh api y", "gh api x\ngh api y",
            "NO_COLOR=1 gh api x", "env NO_COLOR=1 gh api x", "nohup gh api x", "time gh api x", "nice gh api x",
            "timeout 20 gh api x", "! gh api x", 'gh api x -H "A: $HOME"', "gh api x -H 'A: $HOME'",
            'gh api x --template "" --jq .a', "gh api x --jq '.a | .b'", "gh api x --jq '.a\n| .b'",
            "gh api x -H 'A: a > b'", "gh api x -H 'A: a << b'", "gh api x -H 'A: (a); b && c'",
            'gh api x -H "A: a > b (c); d"', "gh api x # comment", "gh api x && date",
            'gh api x -H "A: \\$\'abc\'"',
        ])

    def test_forms_that_stay_in_the_sandbox(self):
        self.assertDenied([
            "gh api x > f", "gh api x 2>/dev/null", "gh api x 2>&-", "gh api x < f", "gh api x <<< y",
            "gh api x --input - <<'EOF'\n{}\nEOF", "gh api x | cat", "gh api x && echo done", "gh api x; echo done",
            "true && gh api x", "gh api x && date -u", "gh api x & gh api y & wait", "cd . && gh api x",
            "X=1; gh api $X", "(gh api x)", "{ gh api x; }", "if true; then gh api x; fi",
            "for i in 1 2; do gh api $i; done", "command gh api x", "/opt/homebrew/bin/gh api x",
            'gh api "$(echo x)"', 'gh api x -H "A: $((1+1))"', "gh api x -H 'A: $(b)'", "gh api x -H 'A: `a`'",
            'gh api x -H "A: \\`a\\`"', "gh api x # see `x`",
            "gh api x --input <(echo)", "gh api x -H $'A: abc'", "gh api x -H $'A: \\x60a\\x60'",
            'gh api x -H $"A: abc"',
        ])


class JudgementTest(CheckTestCase):
    def test_completion_criteria(self):
        self.assertDenied([
            "gh api repos/o/r > out.json", "gh pr list | jq .", "playwright-cli screenshot > a.png",
            "gh pr list && echo done", 'gh pr create --title x --body "$(cat body.md)"',
        ])
        self.assertNotDenied([
            "gh pr list --json number --jq '.[].number'", "gh api repos/o/r 2>&1",
            "playwright-cli screenshot --filename=.playwright-cli/a.png",
            'curl -H "Authorization: Bearer $(gh auth token)" https://api.github.com/user',
        ])

    def test_quoted_and_escaped_operators_are_arguments(self):
        self.assertNotDenied([
            'gh pr create --title x --body "" --base main', "gh pr edit 1 --milestone '' --add-label bug",
            "gh issue list --search '|' --json number", 'gh issue list --search ";" --json number',
            "gh issue list --search \\; --json number",
        ])

    def test_listed_command_that_the_call_does_not_run_itself(self):
        self.assertNotDenied([
            'curl -H "Bearer $(gh auth token)" https://x > f', "x=$(gh pr list | jq .)", "echo `gh pr list | jq .`",
            "gh auth token | cat", "command -v gh", "echo 'gh pr list' | cat", "bash -c 'gh pr list | jq .'",
            "git commit -m \"$(cat <<'EOF'\nDon't; gh pr list\n1) gh pr list\nEOF\n)\"",
            "cat > n.md <<'EOF'\ngh pr list\nEOF", "cat > n.md <<'END-MD'\ngh pr list\nEND-MD",
        ])

    def test_heredoc_body_in_a_substitution(self):
        for body in ["Don't break", "1) first", 'say "a > b"', '5" wide']:
            with self.subTest(body=body):
                reason = self.reason(f"gh pr create --title x --body \"$(cat <<'EOF'\n{body}\nEOF\n)\"")
                self.assertIn("--body-file", reason or "")

    def test_command_after_a_heredoc_in_a_substitution_is_judged(self):
        self.assertDenied(["git commit -m \"$(cat <<'EOF'\nDon't (x\nEOF\n)\" && gh pr list"])

    def test_patterns_and_lists_that_hold_a_listed_word(self):
        self.assertNotDenied([
            'tools=(gh jq); echo "${tools[@]}"', "[[ $x =~ ^(gh|jq)$ ]] && echo y",
            "[[ $x =~ jq|gh ]] && echo y", "[[ $x == a || gh == $x ]]", "ls !(gh|jq)", "ls plugins/(gh|jq)",
            "f() { gh pr list; }", "f () { gh pr list; }", "function f {\ngh pr list\n}",
            "case $x in jq) echo a;; gh) echo b;; esac", "x=$(case $y in a) gh pr list;; esac)",
        ])

    def test_unclosed_test_expression(self):
        self.assertNotDenied(["[[ -n $x\ngh pr list | cat"])
        start = time.monotonic()
        self.assertTrue(self.reason("gh api x " + "[[ " * 30000) is None)
        self.assertLess(time.monotonic() - start, 3)

    def test_text_of_a_heredoc_with_an_unusual_delimiter(self):
        self.assertNotDenied([
            f'git commit -m "$(cat <<{start}\n1) docs say "run\ngh pr list" first\n{end}\n)"'
            for start, end in [("\\EOF", "EOF"), ("END-MD", "END-MD")]])

    def test_entry_that_names_a_path(self):
        self.write_project({"enabled": True, "excludedCommands": ["/opt/bin/gh *", "cd *", "command *"]})
        self.assertNotDenied(["/opt/bin/gh pr list"])
        self.assertDenied(["/opt/bin/gh pr list > f", "cd . && /opt/bin/gh pr list",
                           "command true && /opt/bin/gh pr list"])

    def test_operators_in_a_parameter_expansion(self):
        self.assertNotDenied(["gh pr view ${url%%&*}", "gh api repos/${slug//|/-}", "gh pr view ${url%%<*}"])
        self.assertDenied(["gh pr view ${url%%&*} | cat", "[[ -n $x ]] && gh pr list"])

    def test_command_after_an_unclosed_heredoc_in_a_substitution_is_judged(self):
        self.assertDenied(['git commit -m "$(cat <<EOF\nx)" && gh pr list'])

    def test_redirection_from_a_process_substitution(self):
        self.assertDenied(["gh api x --input - < <(cat f)", "gh api x < <(cat f) < <(cat g)"])

    def test_unreadable_command_is_let_through(self):
        self.assertNotDenied(["gh api 'x > f"])
        # Not a subTest: the command would fill the output of a failure
        self.assertIsNone(self.reason("gh api " + '"$(' * 20000))

    def test_entry_forms(self):
        for entry, covered in [("gh *", True), ("gh:*", True), (" gh * ", True), ("gh pr *", True), ("gh p*", True),
                               ("gh", False), ("gh api *", False), ("g. *", False)]:
            with self.subTest(entry=entry):
                self.write_project({"enabled": True, "excludedCommands": [entry]})
                self.assertEqual(self.reason("gh pr list | cat") is not None, covered)


class ReasonTest(CheckTestCase):
    def test_names_the_fix_for_each_cause(self):
        for command, expected in [
            ("gh pr list | jq .", "--jq"),
            ("gh api x > f", "curl -o"),
            ("cd ../x && gh pr list", "-R OWNER/REPO"),
            ("/usr/bin/gh pr list", "bare name"),
            ("(gh pr list)", "one Bash call per command"),
            ("gh issue create --title 'a `b`'", "backtick"),
            ("playwright-cli screenshot > a.png", "--filename"),
        ]:
            with self.subTest(command=command):
                self.assertIn(expected, self.reason(command) or "")

    def test_leaves_out_other_causes_and_commands(self):
        reason = self.reason("gh pr list | jq .")
        for text in ["--filename", "-R OWNER/REPO", "curl -o"]:
            self.assertNotIn(text, reason)
        self.assertNotIn("curl -o", self.reason("playwright-cli screenshot > a.png"))


class ConditionTest(CheckTestCase):
    COMMAND = "gh pr list | jq ."

    def test_option_unset_or_category_disabled(self):
        self.assertNotDenied([self.COMMAND], config=Config())
        self.assertNotDenied([self.COMMAND], config=Config(sandbox_commands=["gh"], disabled=["sandbox"]))

    def test_option_from_the_environment(self):
        config = load_config({"CLAUDE_PLUGIN_OPTION_SANDBOX_EXCLUDED_COMMANDS": "gh, playwright-cli"})
        self.assertEqual(config.sandbox_commands, {"gh", "playwright-cli"})

    def test_sandbox_off(self):
        self.write_project({"enabled": False, "excludedCommands": EXCLUDED})
        self.assertNotDenied([self.COMMAND])

    def test_unsandboxed_retry(self):
        self.assertNotDenied([self.COMMAND], disable_sandbox=True)
        self.write_project({"enabled": True, "excludedCommands": EXCLUDED, "allowUnsandboxedCommands": False})
        self.assertIsNotNone(self.reason(self.COMMAND, disable_sandbox=True))

    def test_existing_deny_keeps_its_reason(self):
        self.assertIn("gh.pr-merge", evaluate("gh pr merge 1 | cat", self.project, self.config).reason)

    def test_replaces_an_ask_and_the_exemption(self):
        config = Config(sandbox_commands=["gh"], trust_own_issues_and_prs=True)
        with mock.patch("agent_guard.github.check", side_effect=AssertionError("looked up")):
            self.assertIsNotNone(self.reason("gh pr comment 1 -b x 2>/dev/null", config=config))


class SettingsTest(SettingsDirs, unittest.TestCase):
    def setUp(self):
        self.use_settings_dirs()

    def test_nothing_set(self):
        self.assertEqual(load_settings(self.project), (False, (), True))

    def test_first_file_wins_and_entries_add_up(self):
        write_settings(self.user, "settings.json", {"enabled": True, "excludedCommands": ["a"]})
        self.assertEqual(load_settings(self.project), (True, ("a",), True))
        self.write_project({"enabled": False, "excludedCommands": ["b"]}, "settings.json")
        self.assertEqual(load_settings(self.project), (False, ("b", "a"), True))
        self.write_project({"enabled": True, "excludedCommands": ["c"]})
        self.assertEqual(load_settings(self.project), (True, ("c", "b", "a"), True))

    def test_user_file_is_in_the_home_directory_by_default(self):
        write_settings(os.path.join(self.user, ".claude"), "settings.json", {"enabled": True})
        with mock.patch.dict(os.environ, {"HOME": self.user}):
            del os.environ["CLAUDE_CONFIG_DIR"]
            self.assertTrue(load_settings(self.project).enabled)

    def test_user_false_overrides_project_true(self):
        write_settings(self.user, "settings.json", {"allowUnsandboxedCommands": False})
        self.write_project({"allowUnsandboxedCommands": True})
        self.assertFalse(load_settings(self.project).allow_unsandboxed)

    def test_unreadable_files_count_as_not_set(self):
        write_settings(self.user, "settings.json", {"enabled": True, "excludedCommands": ["gh *"]})
        path = os.path.join(self.project, ".claude", "settings.local.json")
        os.makedirs(os.path.dirname(path))
        for content in [b"{", b"[]", b'{"sandbox": true}', b"\xff\xfe", b"[" * 100000,
                        b'{"sandbox": {"enabled": "yes", "excludedCommands": "gh"}}',
                        b'{"sandbox": {"excludedCommands": [1, null]}}']:
            with self.subTest(content=content[:40]):
                with open(path, "wb") as f:
                    f.write(content)
                self.assertEqual(load_settings(self.project), (True, ("gh *",), True))

    def test_missing_project_directory(self):
        write_settings(self.user, "settings.json", {"enabled": True})
        self.assertTrue(load_settings(os.path.join(self.project, "gone")).enabled)


class CheckoutTest(SettingsDirs, RepoTestCase):
    def test_worktree_and_subdirectory_read_the_main_checkouts_local_file(self):
        worktree = os.path.join(self.tmp, "linked")
        run_git("worktree", "add", "--quiet", "--detach", worktree, cwd=self.repo)
        write_settings(os.path.join(self.repo, ".claude"), "settings.local.json", {"enabled": True})
        subdirectory = os.path.join(self.repo, "plugins")
        for start in [self.repo, subdirectory, worktree]:
            with self.subTest(start=start):
                self.use_settings_dirs(project=start)
                self.assertTrue(load_settings(start).enabled)
        write_settings(os.path.join(worktree, ".claude"), "settings.local.json", {"enabled": False})
        self.assertTrue(load_settings(worktree).enabled)


if __name__ == "__main__":
    unittest.main()
