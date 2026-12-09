"""Regression tests for the git push guard (the paths checked in the original guard-git-push.py)."""
import unittest

from helpers import RepoTestCase, decide, run_git
from agent_guard.config import Config


class AllowTest(RepoTestCase):
    def test_allow(self):
        self.assertDecisions("allow", [
            "git status",
            'git commit -m "fix push bug (x)"',
            "git push",
            "git push -u origin feat/x",
            "git push --set-upstream origin feat/x",
            "git push origin HEAD",
            "git push origin @",
            "git push origin feat/x:feat/x",
            "git push --dry-run --no-verify origin feat/x",
            'bash -c "git push origin feat/x"',
            "gh pr view 1",
            "grep push .github/workflows/ci.yml",
            "git config --get remote.origin.url",
            "git config user.name",
            f"pushd /tmp && git -C {self.repo} push",
            "ls -la",
            "pnpm test",
            "$EDITOR README.md",
        ])


class DenyTest(RepoTestCase):
    def test_deny(self):
        self.assertDecisions("deny", [
            "git push origin main",
            "git push origin HEAD:main",
            "git push origin @:main",
            "git push origin feat/x:refs/heads/main",
            "git push origin feat/x:heads/main",
            "git push --force",
            "git push --force-w origin feat/x",
            "git push --dele origin feat/x",
            "git push --mirr",
            "git push --all",
            "git push -uf origin feat/x",
            "git push origin +feat/x",
            "git push origin :feat/x",
            'git pu"sh" origin main',
            "env git push origin main",
            "env -i git push origin main",
            "command git push origin main",
            'bash -ec "git push origin main"',
            'sh -c "cd /tmp; git push --force"',
            "eval git push origin main",
            "FOO=1 git push origin main",
            f"cd {self.repo} && git push origin main",
            "sudo git push origin main",
        ])

    def test_shell_fed_from_stdin_is_analyzed(self):
        # The original asked here; now the contents passed on stdin or as a here-string are analysed and denied
        self.assertDecisions("deny", [
            'echo "git push origin main" | sh',
            'bash <<< "git push origin main"',
            "bash <<EOF\ngit push origin main\nEOF",
        ])


class AskTest(RepoTestCase):
    def test_ask(self):
        self.assertDecisions("ask", [
            "git push --tags",
            "git push --repo=origin",
            "git push -o ci.skip origin feat/x",
            "git -c alias.p=push p origin main",
            "git -c remote.origin.push=x push",
            "GIT_CONFIG_PARAMETERS=x git push",
            "git $(echo push) origin main",
            "echo main | xargs git push origin",
            'git push origin "refs/heads/*:refs/heads/*"',
            "git push origin 'unclosed",
            "env -C /tmp git push",
            "git --git-dir=/other/.git push",
            'git config alias.x "push origin main"',
            "git config remote.origin.push x",
            "pushd /tmp && git push",
            "(cd /tmp) && git push",
            "cd $DIR && git push",
            'echo "git push origin main"',
            "$GIT push origin main",
            "bash ./deploy.sh && git push",
        ])


class StateDependentTest(RepoTestCase):
    def test_on_main(self):
        self.checkout("main")
        self.assertDecisions("deny", ["git push", "git push origin HEAD", "git push origin @"])

    def test_alias_chain(self):
        self.git_config("alias.p2", "p1")
        self.git_config("alias.p1", "push origin main")
        self.assertEqual(decide("git p2", self.repo), "ask")

    def test_remote_push_refspec(self):
        self.git_config("remote.origin.push", "refs/heads/feat/x:refs/heads/main")
        self.assertEqual(decide("git push origin feat/x", self.repo), "ask")

    def test_push_default_upstream_to_main(self):
        self.git_config("push.default", "upstream")
        run_git("config", "branch.feat/x.merge", "refs/heads/main", cwd=self.repo)
        self.addCleanup(run_git, "config", "branch.feat/x.merge", "refs/heads/feat/x", cwd=self.repo)
        self.assertDecisions("deny", [
            "git push origin feat/x",
            "git push origin refs/heads/feat/x",
            "git push origin heads/feat/x",
        ])

    def test_branch_named_heads_prefix(self):
        # Don't strip the prefix twice ourselves: refs/heads/heads/feat is the branch heads/feat
        run_git("branch", "heads/feat", cwd=self.repo)
        self.addCleanup(run_git, "branch", "-D", "heads/feat", cwd=self.repo)
        self.git_config("branch.heads/feat.remote", "origin")
        self.git_config("branch.heads/feat.merge", "refs/heads/main")
        self.git_config("push.default", "upstream")
        self.assertEqual(decide("git push origin refs/heads/heads/feat", self.repo), "deny")

    def test_extra_protected_branch(self):
        config = Config(protected=["develop"])
        self.assertEqual(decide("git push origin feat/x:develop", self.repo, config), "deny")
        self.assertEqual(decide("git push origin feat/x:develop", self.repo), "allow")


class ReviewRegressionTest(RepoTestCase):
    """Bypasses found by code-review."""

    def test_comment_line_does_not_disable_checks(self):
        self.assertDecisions("deny", [
            "# step 1\ngit push --force origin feat/x",
            "git status # check\ngit push origin main",
        ])
        self.assertDecisions("allow", ["git status # push origin main --force", "echo issue#1 && git status"])

    def test_line_continuation(self):
        self.assertDecisions("deny", ["git push \\\n  --force origin feat/x", "git push origin \\\n  main"])

    def test_redirections_are_not_arguments(self):
        self.assertDecisions("allow", [
            "git push origin feat/x 2>&1", "git push origin feat/x > /tmp/log", "git push origin feat/x &> log",
            "git push 2>/dev/null", "git push origin feat/x 2>&1 | tail -5",
        ])
        self.assertDecisions("deny", ["git push origin main 2>&1", "git push >log origin main"])
        self.checkout("main")
        self.assertDecisions("deny", ["git push > push.log", "git push 2>&1"])

    def test_wrapper_options_with_values(self):
        self.assertDecisions("deny", [
            "nice -n 10 git push --force origin feat/x", "exec -a x git push origin main",
            "time -o /tmp/t git push origin main",
        ])

    def test_dynamic_push_arguments(self):
        self.assertDecisions("ask", [
            "git push $FLAGS origin feat/x", "git push ${FORCE:+--force} origin feat/x",
            "git push origin `git branch --show-current`",
        ])

    def test_quoted_heredoc_marker_hides_nothing(self):
        self.assertDecisions("deny", [
            'echo "x<<EOF"\ngit push --force origin feat/x',
            "echo 'cout<<endl'\ngit push origin main",
        ])

    def test_other_push_commands(self):
        self.assertDecisions("ask", [
            "git subtree push --prefix=dist origin main", "git send-pack /tmp/x main",
        ])

    def test_push_remote_resolution(self):
        run_git("remote", "add", "bk", f"{self.tmp}/no-such-backup", cwd=self.repo)
        self.addCleanup(run_git, "remote", "remove", "bk", cwd=self.repo)
        self.git_config("remote.bk.mirror", "true")
        self.git_config("remote.pushDefault", "bk")
        self.assertEqual(decide("git push", self.repo), "deny")
        self.git_config("branch.feat/x.pushRemote", "origin")
        self.assertEqual(decide("git push", self.repo), "allow")

    def test_git_state_changed_earlier_in_command(self):
        self.assertDecisions("ask", [
            "git remote add --mirror=push bk /tmp/x && git push bk",
            "git remote set-url origin /tmp/other", "git remote rename origin old",
            "export GIT_DIR=/other/.git; git push", "declare -x GIT_CONFIG_PARAMETERS=x && git push",
        ])
        self.assertDecisions("allow", ["git remote -v", "git remote show origin", "export FOO=1; git push"])

    def test_arithmetic_shift_is_not_a_heredoc(self):
        self.assertDecisions("deny", [
            "echo $((x<<EOF))\ngit push origin main\nEOF",
            "(( y = x<<EOF ))\ngit push --force origin feat/x\nEOF",
            "echo $((1<<EOF))\ngit push origin main\nEOF",
        ])

    def test_embedded_shell_commands(self):
        self.assertDecisions("deny", [
            "git submodule foreach 'git push --force'", "git submodule foreach --recursive 'rm -rf ~'",
            "git rebase -x 'git push -f' main", "git rebase --exec='gh pr merge 1' main",
            "git bisect run sh -c 'git push origin main'",
        ])
        self.assertDecisions("allow", ["git submodule foreach 'git status'", "git rebase -x 'pnpm test' main"])

    def test_missing_directory_fails_closed(self):
        self.assertEqual(decide("git -C /nonexistent/wt push origin feat/x", self.repo), "ask")

    def test_alias_in_untracked_directory(self):
        self.assertEqual(decide("cd $DIR && git p1", self.repo), "ask")
        self.assertEqual(decide("cd $DIR && git status", self.repo), "allow")

    def test_git_run_through_another_command(self):
        # The first word of an argument is git, or a git-<name> program
        self.assertDecisions("ask", [
            "watch git push origin main", "watch 'git push origin main'",
            "watch /usr/libexec/git-core/git-push origin main", "parallel ::: 'git push origin main'",
            "watch ./git-push.sh origin main",
        ])
        # A file name that merely starts with git is not git
        self.assertDecisions("allow", [
            "sed -n 60,125p hooks/agent_guard/git_push.py", "cat hooks/agent_guard/git_push.py",
            "grep -n push hooks/agent_guard/git_push.py", "grep push github.py",
        ])


class HeredocTest(RepoTestCase):
    def test_heredoc_body_is_data(self):
        # A commit message body is not treated as commands (an apostrophe does not break parsing)
        command = "git commit -F - <<'EOF'\nfix: don't git push origin main here\nEOF"
        self.assertEqual(decide(command, self.repo), "allow")

    def test_heredoc_in_command_substitution(self):
        command = 'git commit -m "$(cat <<\'EOF\'\nfeat: it\'s done\n\nmentions git push --force\nEOF\n)"'
        self.assertEqual(decide(command, self.repo), "allow")


if __name__ == "__main__":
    unittest.main()
