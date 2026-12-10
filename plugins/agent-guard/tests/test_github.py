"""Tests for the trust_own_issues_and_prs exemption. gh is always stubbed; no test reaches the network."""
import json
import os
import shlex
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from helpers import RepoTestCase, decide, run_git
from agent_guard import github
from agent_guard.catalog import RULES
from agent_guard.config import Config
from agent_guard.engine import evaluate
from agent_guard.rules import Rule

ON = Config(trust_own_issues_and_prs=True)
ME = "mach3"


CURRENT = "https://github.com/o/r"
CURRENT_VIEW = ["repo", "view", "--json", "url"]
USER_LOOKUP = ["api", "--hostname", "github.com", "user", "--jq", ".login"]


class StubGh:
    """Stands in for github.run_gh. Records every call; answers as if the item was opened by author.

    `gh repo view` answers current without a repository argument, and repos[value] (default current) with one.
    A value mapped to None fails as an unknown repository.
    """

    def __init__(self, author=ME, login=ME, url=None, fail=None, returncode=0, current=CURRENT, repos=None):
        self.calls = []
        self.author, self.login, self.url, self.fail, self.returncode = author, login, url, fail, returncode
        self.current, self.repos = current, repos or {}

    def __call__(self, args, cwd, timeout):
        self.calls.append(list(args))
        if self.fail:
            raise self.fail
        if self.returncode:
            return self.returncode, "", "GraphQL: Could not resolve to a PullRequest\n"
        if args[0] == "api":
            return 0, self.login + "\n", ""
        if args[:2] == ["repo", "view"]:
            url = self.repos.get(args[2], self.current) if args[2] != "--json" else self.current
            if url is None:
                return 1, "", "GraphQL: Could not resolve to a Repository\n"
            return 0, json.dumps({"url": url}), ""
        kind = "pull" if args[0] == "pr" else "issues"
        url = self.url or f"https://github.com/o/r/{kind}/3"
        return 0, json.dumps({"author": {"login": self.author}, "url": url}), ""


class GithubTestCase(RepoTestCase):
    def stub(self, **kwargs):
        stub = StubGh(**kwargs)
        patcher = mock.patch.object(github, "run_gh", stub)
        patcher.start()
        self.addCleanup(patcher.stop)
        return stub

    def check(self, command, kind="pr"):
        return github.check(command, self.repo, kind)


class ParseTest(GithubTestCase):
    def test_lookup_uses_the_selector_and_repo_as_given(self):
        cases = {
            "gh pr edit 3 -t x": ["pr", "view", "3"],
            "gh pr edit --remove-milestone 77": ["pr", "view", "77"],
            "gh pr edit -t x": ["pr", "view"],
            "gh pr edit feat/x --title=x": ["pr", "view", "feat/x"],
            "gh pr ready": ["pr", "view"],
            "gh pr ready 3 --undo=true": ["pr", "view", "3"],
            "gh pr close 3 --delete-branch=false": ["pr", "view", "3"],
            "gh pr reopen https://github.com/o/r/pull/3": ["pr", "view", "https://github.com/o/r/pull/3"],
            "gh pr edit 3 -R o/r -b x": ["pr", "view", "3", "--repo", "o/r"],
            "gh pr edit 3 --repo=github.com/o/r -F -": ["pr", "view", "3", "--repo", "github.com/o/r"],
            # Quoted or escaped braces and globs are literal
            "gh pr edit 3 -t \"[WIP] why?\" -b '{a,b} *'": ["pr", "view", "3"],
            "gh pr edit 3 -t \\[x\\]": ["pr", "view", "3"],
            # A quoted "<<EOF" is a value, not a heredoc, and keeps its position
            'gh pr edit -t "<<EOF" 3': ["pr", "view", "3"],
            "gh pr edit 3 -F - <<'EOF'\nbody\nEOF": ["pr", "view", "3"],
        }
        for command, view in cases.items():
            with self.subTest(command=command):
                stub = self.stub()
                self.assertEqual(self.check(command), (True, "editing your own PR"))
                # The two lookups run concurrently, so their order is not fixed
                self.assertCountEqual(stub.calls, [view + ["--json", "author,url"], USER_LOOKUP])

    def test_issue_subcommands(self):
        for command in ["gh issue edit 5 --add-label bug --remove-type", "gh issue close 5 -r completed",
                        "gh issue close 5 --duplicate-of 4", "gh issue reopen 5",
                        "gh issue edit https://github.com/o/r/issues/5 --parent 1"]:
            with self.subTest(command=command):
                self.stub()
                self.assertEqual(self.check(command, "issue"), (True, "editing your own issue"))

    def test_comments_also_look_up_the_current_repository(self):
        cases = {
            "gh pr comment 3 -b x": ("pr", ["pr", "view", "3"]),
            "gh pr comment -F - <<'EOF'\nbody\nEOF": ("pr", ["pr", "view"]),
            "gh pr comment 3 --edit-last --create-if-none -b x": ("pr", ["pr", "view", "3"]),
            "gh pr comment 3 -b x --delete-last=false --yes": ("pr", ["pr", "view", "3"]),
            "gh pr comment 3 -R o/r -b x": ("pr", ["pr", "view", "3", "--repo", "o/r"]),
            "gh pr close 3 -c bye": ("pr", ["pr", "view", "3"]),
            "gh pr reopen 3 --comment=hi": ("pr", ["pr", "view", "3"]),
            "gh issue comment 5 -b x": ("issue", ["issue", "view", "5"]),
            "gh issue close 5 -c x -r completed": ("issue", ["issue", "view", "5"]),
            "gh issue reopen 5 -c x": ("issue", ["issue", "view", "5"]),
            # An empty comment still counts as one
            "gh issue close 5 --comment=": ("issue", ["issue", "view", "5"]),
        }
        for command, (kind, view) in cases.items():
            with self.subTest(command=command):
                stub = self.stub()
                self.assertEqual(self.check(command, kind),
                                 (True, f"commenting on your own {github.NOUN[kind]} in the current repository"))
                self.assertCountEqual(stub.calls, [view + ["--json", "author,url"], USER_LOOKUP, CURRENT_VIEW])

    def test_forms_that_are_never_exempted_query_nothing(self):
        pr_commands = [
            "gh pr review 3 --approve", "gh pr lock 3", "gh pr unlock 3",
            "gh pr comment 3 --delete-last", "gh pr comment 3 -e", "gh pr comment 3 --web", "gh pr comment 1 2 -b x",
            "gh pr close 3 -d", "gh pr close 3 --delete-branch", "gh pr close 3 --delete-branch=true",
            "gh pr edit 3 --no-such-flag", "gh pr edit 3 -tTitle", "gh pr close 3 -d=false", "gh pr edit 3 -tb x",
            "gh pr edit 3 -- -t", "gh pr edit 3 -R o/r --repo o/r", "gh pr ready 3 --undo=maybe",
            "gh pr edit 3 -t", "gh pr close", "gh pr reopen", "gh pr edit 1 2",
            "gh pr edit https://ghe.example.com/o/r/pull/3", "gh pr edit http://github.com/o/r/pull/3",
            "gh pr edit https://github.com/o/r/issues/3", "gh pr edit 3 -R ghe.example.com/o/r",
            "gh pr edit 3 --repo=https://github.com/o/r",
            "gh -R o/r pr edit 3", "/usr/local/bin/gh pr edit 3", "gh issue edit 3",
            "gh pr edit 3 -t x && gh pr edit 4 -t y", "gh pr edit 3 --body \"$(cat f)\"", "gh pr edit 3 -t `x`",
            # The shell expands redirection targets and heredoc bodies whose delimiter is not quoted
            'gh pr edit 3 -t x 2> "$(git push -f origin main)"', "gh pr edit 3 -t x > `gh pr close 9`",
            "gh pr edit 3 -F - <<EOF\n$(gh pr close 9)\nEOF", 'gh pr edit 3 -F - <<-EOF\n\t`gh pr close 9`\n\tEOF',
            # Brace expansion and globs turn one word into several arguments
            "gh pr edit 3 -t {x,--repo=o/other}", "gh pr edit 3 -t x*", "gh pr edit 3 -t x?", "gh pr edit [0-9]",
        ]
        issue_commands = [
            "gh issue comment -b x", "gh issue comment 5 --delete-last --yes", "gh issue delete 5",
            "gh issue transfer 5 o/r2", "gh issue pin 5", "gh issue lock 5", "gh issue edit 5 6",
            "gh issue edit https://github.com/o/r/pull/5",
        ]
        for kind, commands in [("pr", pr_commands), ("issue", issue_commands)]:
            for command in commands:
                with self.subTest(command=command):
                    stub = self.stub()
                    exempt, why = self.check(command, kind)
                    self.assertFalse(exempt)
                    self.assertTrue(why)
                    self.assertEqual(stub.calls, [])


class AuthorTest(GithubTestCase):
    def test_someone_elses_item(self):
        self.stub(author="someone")
        self.assertEqual(self.check("gh pr edit 3 -t x"), (False, "the PR was opened by someone, not by mach3"))

    def test_comment_on_your_own_item_in_another_repository(self):
        self.stub(url="https://github.com/o/other/issues/3")
        self.assertEqual(self.check("gh issue comment 3 -b x", "issue"),
                         (False, f"the issue is in https://github.com/o/other, not the current repository {CURRENT}"))
        # Edits keep no repository condition
        self.assertTrue(self.check("gh issue edit 3 -t x", "issue")[0])

    def test_comment_repositories_compare_case_insensitively(self):
        self.stub(url="https://github.com/O/R/pull/3")
        self.assertTrue(self.check("gh pr comment 3 -b x")[0])

    def test_comment_on_someone_elses_item(self):
        self.stub(author="someone")
        self.assertEqual(self.check("gh pr comment 3 -b x"), (False, "the PR was opened by someone, not by mach3"))

    def test_comment_when_the_current_repository_is_not_on_github(self):
        self.stub(current="https://ghe.example.com/o/r")
        self.assertEqual(self.check("gh pr comment 3 -b x"), (False, "the current repository is not on github.com"))

    def test_comment_when_the_current_repository_cannot_be_looked_up(self):
        self.stub(current=None)
        self.assertEqual(self.check("gh pr comment 3 -b x"),
                         (False, "gh repo view failed: GraphQL: Could not resolve to a Repository"))

    def test_logins_compare_case_insensitively(self):
        self.stub(author="Mach3")
        self.assertTrue(self.check("gh pr edit 3 -t x")[0])

    def test_lookup_failures_keep_the_ask(self):
        cases = [
            (dict(fail=OSError("no gh")), "cannot run gh"),
            (dict(fail=subprocess.TimeoutExpired("gh", 4)), "gh answered too slowly, so the lookup was stopped"),
            (dict(returncode=1), "gh pr view failed: GraphQL: Could not resolve to a PullRequest"),
            (dict(url="https://ghe.example.com/o/r/pull/3"), "the PR is not on github.com"),
            (dict(login=""), "cannot read the signed-in github.com user"),
        ]
        for kwargs, why in cases:
            with self.subTest(kwargs=kwargs):
                self.stub(**kwargs)
                self.assertEqual(self.check("gh pr edit 3 -t x"), (False, why))

    def test_budget_runs_out(self):
        self.stub()
        with mock.patch.object(github, "GH_BUDGET", 0):
            self.assertEqual(self.check("gh pr edit 3 -t x"),
                             (False, "gh answered too slowly, so the lookup was stopped"))


class RunGhTest(unittest.TestCase):
    """The real runner, with a fake gh on PATH."""

    def fake_gh(self, script):
        tmp = tempfile.mkdtemp(prefix="agent-guard-gh-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = os.path.join(tmp, "gh")
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + script)
        os.chmod(path, 0o755)
        patcher = mock.patch.dict(os.environ, {"PATH": tmp + os.pathsep + os.environ["PATH"]})
        patcher.start()
        self.addCleanup(patcher.stop)
        return tmp

    def test_runs_without_prompts_or_stdin(self):
        self.fake_gh('echo "$GH_PROMPT_DISABLED $*"; cat\n')
        self.assertEqual(github.run_gh(["api", "user"], None, 4), (0, "1 api user\n", ""))

    def test_timeout_kills_gh_and_its_children(self):
        tmp = self.fake_gh('sleep 30 &\necho $! > "$(dirname "$0")/child"\nwait\n')
        started = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            github.run_gh(["api", "user"], None, 0.5)
        self.assertLess(time.monotonic() - started, 5)
        with open(os.path.join(tmp, "child")) as f:
            child = int(f.read())
        for _ in range(50):
            try:
                os.kill(child, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        else:
            self.fail("the child of gh is still running")


class CreateTest(GithubTestCase):
    def test_issue_create_in_the_current_repository(self):
        stub = self.stub()
        self.assertEqual(self.check("gh issue create -t x -F - <<'EOF'\nbody\nEOF", "issue"),
                         (True, "creating an issue in the current repository"))
        self.assertEqual(stub.calls, [])

    def test_pr_create_on_a_pushed_branch(self):
        stub = self.stub()
        self.assertTrue(self.check("gh pr create --fill -d")[0])
        self.assertEqual(stub.calls, [])

    def test_pr_create_that_may_push(self):
        self.stub()
        for command in ["gh pr create -H other --fill", "gh pr create --head=other"]:
            with self.subTest(command=command):
                self.assertFalse(self.check(command)[0])
        self.checkout("main")  # no upstream
        self.assertEqual(self.check("gh pr create --fill"),
                         (False, "the current branch has no upstream, so gh pr create may push it"))

    def test_pr_create_whose_upstream_is_not_the_same_branch_on_a_remote(self):
        # HEAD equals the upstream, but gh would still push: the upstream is local, or another branch
        self.stub()
        # origin/other/topic ends with /topic, but it is origin's other/topic, not topic
        run_git("update-ref", "refs/remotes/origin/other/topic", "HEAD", cwd=self.repo)
        for branch, start in [("feat/local", "main"), ("develop", "origin/main"), ("topic", "origin/other/topic")]:
            with self.subTest(branch=branch):
                run_git("checkout", "--quiet", "--track", "-B", branch, start, cwd=self.repo)
                self.addCleanup(run_git, "checkout", "--quiet", "feat/x", cwd=self.repo)
                exempt, why = self.check("gh pr create --fill")
                self.assertFalse(exempt)
                self.assertIn("is not the current branch on a remote", why)

    def test_pr_create_differing_from_upstream(self):
        # The upstream is the same branch on a remote, at another commit
        self.stub()
        # A child of HEAD made on the spot, so the test needs no history (CI clones shallowly)
        child = subprocess.run(
            ["git", "-c", "user.name=test", "-c", "user.email=test@example.com", "commit-tree", "HEAD^{tree}",
             "-p", "HEAD", "-m", "ahead"],
            cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()
        run_git("update-ref", "refs/remotes/origin/feat/behind", child, cwd=self.repo)
        run_git("checkout", "--quiet", "-B", "feat/behind", "HEAD", cwd=self.repo)
        self.addCleanup(run_git, "checkout", "--quiet", "feat/x", cwd=self.repo)
        self.git_config("branch.feat/behind.remote", "origin")
        self.git_config("branch.feat/behind.merge", "refs/heads/feat/behind")
        self.assertEqual(self.check("gh pr create --fill"),
                         (False, "the current branch differs from its upstream, so gh pr create may push it"))


class CreateWithRepoTest(GithubTestCase):
    COMMANDS = [("issue", "gh issue create -t x --repo {}"), ("pr", "gh pr create --fill -R {}")]

    def test_values_naming_the_current_repository(self):
        values = ["o/r", "O/R", "github.com/o/r", "GitHub.com/o/r", "https://github.com/o/r",
                  "https://github.com/o/r.git", "https://github.com/o/r/", "https://github.com/o/r.git/",
                  "git@github.com:o/r.git", "git@github.com:o/r"]
        for kind, template in self.COMMANDS:
            for value in values:
                with self.subTest(kind=kind, value=value):
                    stub = self.stub()
                    self.assertEqual(self.check(template.format(value), kind),
                                     (True, f"creating {github.A_NOUN[kind]} in the current repository"))
                    self.assertCountEqual(stub.calls, [CURRENT_VIEW, ["repo", "view", value, "--json", "url"]])

    def test_canonical_urls_compare_case_insensitively(self):
        self.stub(current="https://github.com/Mach3/Repo", repos={"mach3/repo": "https://github.com/mach3/repo"})
        self.assertTrue(self.check("gh issue create -t x --repo mach3/repo", "issue")[0])

    def test_another_repository(self):
        self.stub(repos={"o/other": "https://github.com/o/other"})
        self.assertEqual(self.check("gh issue create -t x --repo o/other", "issue"),
                         (False, "--repo names https://github.com/o/other, not the current repository "
                                 "https://github.com/o/r"))

    def test_forms_rejected_without_a_lookup(self):
        values = ["", "-x/y", "o/-r", "ghe.example.com/o/r", "https://ghe.example.com/o/r",
                  "https://github.com@evil.example/o/r", "https://github.com.evil.example/o/r",
                  "http://github.com/o/r", "https://github.com:443/o/r", "o/r/x", "www.github.com/o/r",
                  "ssh://git@github.com/o/r",
                  # The whole value must match: a pattern anchored with $ would also accept a trailing newline
                  "o/r\n"]
        for value in values:
            with self.subTest(value=value):
                stub = self.stub()
                exempt, why = self.check(f"gh issue create -t x --repo={shlex.quote(value)}", "issue")
                self.assertFalse(exempt)
                self.assertTrue(why.startswith("--repo must name a github.com repository"), why)
                self.assertEqual(stub.calls, [])

    def test_lookup_failures(self):
        cases = [
            (dict(fail=OSError("no gh")), "cannot run gh"),
            (dict(fail=subprocess.TimeoutExpired("gh", 4)), "gh answered too slowly, so the lookup was stopped"),
            (dict(returncode=1), "gh repo view failed: GraphQL: Could not resolve to a PullRequest"),
            (dict(current=None), "gh repo view failed: GraphQL: Could not resolve to a Repository"),
            (dict(repos={"o/r": None}), "gh repo view failed: GraphQL: Could not resolve to a Repository"),
            (dict(current="https://ghe.example.com/o/r"), "the current repository is not on github.com"),
            (dict(repos={"o/r": "https://ghe.example.com/o/r"}),
             "--repo names https://ghe.example.com/o/r, which is not on github.com"),
        ]
        for kwargs, why in cases:
            with self.subTest(kwargs=kwargs):
                self.stub(**kwargs)
                self.assertEqual(self.check("gh issue create -t x --repo o/r", "issue"), (False, why))

    def test_budget_runs_out(self):
        self.stub()
        with mock.patch.object(github, "GH_BUDGET", 0):
            self.assertEqual(self.check("gh issue create -t x --repo o/r", "issue"),
                             (False, "gh answered too slowly, so the lookup was stopped"))

    def test_repo_given_twice(self):
        stub = self.stub()
        self.assertEqual(self.check("gh issue create -R o/r --repo o/r -t x", "issue"),
                         (False, "--repo is given more than once"))
        self.assertEqual(stub.calls, [])

    def test_pr_create_that_may_push_is_not_looked_up(self):
        stub = self.stub()
        self.checkout("main")  # no upstream
        self.assertEqual(self.check("gh pr create -R o/r --fill"),
                         (False, "the current branch has no upstream, so gh pr create may push it"))
        self.assertEqual(stub.calls, [])

    def test_gh_repo_set(self):
        why = "GH_REPO is set, so gh may create it in another repository"
        with mock.patch.dict(os.environ, {"GH_REPO": "o/r"}):
            for command, kind in [("gh issue create -t x", "issue"), ("gh pr create --fill", "pr"),
                                  ("gh issue create -R o/r -t x", "issue")]:
                with self.subTest(command=command):
                    stub = self.stub()
                    self.assertEqual(self.check(command, kind), (False, why))
                    self.assertEqual(stub.calls, [])
        with mock.patch.dict(os.environ, {"GH_REPO": ""}):
            self.stub()
            self.assertTrue(self.check("gh pr create --fill")[0])


class EvaluateTest(GithubTestCase):
    def reason(self, command, config):
        result = evaluate(command, self.repo, config)
        return result.reason if result else None

    def test_option_off_changes_nothing(self):
        stub = self.stub()
        pr_write, issue_write = github.RULE_KINDS["pr"], github.RULE_KINDS["issue"]
        for command, rule in [("gh pr create --fill", pr_write), ("gh pr edit 1", pr_write),
                              ("gh pr close 1", pr_write), ("gh pr ready 1", pr_write),
                              ("gh issue create -t x", issue_write), ("gh issue edit 1", issue_write),
                              ("gh pr comment 1 -b x", pr_write), ("gh pr close 1 -c x", pr_write),
                              ("gh issue comment 1 -b x", issue_write), ("gh issue reopen 1 -c x", issue_write),
                              ("gh pr create -R o/r --fill", pr_write),
                              ("gh issue create --repo o/r -t x", issue_write)]:
            with self.subTest(command=command):
                self.assertEqual(self.reason(command, Config()), f"{rule.reason} ({rule.id})")
        self.assertEqual(stub.calls, [])

    def test_own_items_are_let_through(self):
        self.stub()
        self.assertDecisions("allow", [
            "gh pr edit 3 -t x", "gh pr ready", "gh issue close 5", "gh issue create -t x -b y",
            "gh pr create --fill", "gh pr edit 3 --body-file - <<'EOF'\nbody with $HOME and `x`\nEOF",
            "gh pr edit 3 -t x > /dev/null 2>&1", "gh issue create --repo o/r -t x", "gh pr create --repo o/r --fill",
            "gh pr comment 3 -b x", "gh issue comment 5 --body-file - <<'EOF'\nbody\nEOF", "gh issue close 5 -c x",
        ], config=ON)

    def test_another_repository_asks_with_the_reason(self):
        self.stub(repos={"o/other": "https://github.com/o/other"})
        self.assertEqual(decide("gh issue create --repo o/other -t x", self.repo, ON), "ask")
        self.assertTrue(self.reason("gh issue create --repo o/other -t x", ON).endswith(
            "[trust_own_issues_and_prs: --repo names https://github.com/o/other, not the current repository "
            "https://github.com/o/r]"))

    def test_others_items_ask_with_the_reason(self):
        self.stub(author="someone")
        self.assertEqual(decide("gh pr edit 3 -t x", self.repo, ON), "ask")
        self.assertTrue(self.reason("gh pr edit 3 -t x", ON).endswith(
            "(gh.pr-write) [trust_own_issues_and_prs: the PR was opened by someone, not by mach3]"))

    def test_combined_or_wrapped_commands_still_ask(self):
        stub = self.stub()
        self.assertDecisions("ask", [
            "gh pr checkout 12 && gh pr edit -t x", "GH_REPO=o/r gh pr edit 3 -t x", "bash -c 'gh pr edit 3 -t x'",
            "gh pr edit 3 --body \"$(cat f)\"", "nohup gh pr edit 3 -t x",
        ], config=ON)
        self.assertEqual(stub.calls, [])

    def test_decisions_from_elsewhere_get_no_exemption_and_no_note(self):
        stub = self.stub()
        result = evaluate("sudo gh pr edit 3 -t x", self.repo, ON)
        self.assertEqual(result.decision, "ask")
        self.assertNotIn("trust_own_issues_and_prs", result.reason)
        # An extra rule that reuses the built-in id is not the built-in rule
        lookalike = Rule("gh.pr-write", "custom", "ask", "gh", "custom", args=["pr", "edit"])
        config = Config(rules=list(RULES) + [lookalike], trust_own_issues_and_prs=True)
        self.assertEqual(decide("gh pr edit 3 -t x", self.repo, config), "ask")
        self.assertEqual(stub.calls, [])

    def test_denials_stay(self):
        # Every gh deny case in test_rules.py, with the option on
        self.stub()
        self.assertDecisions("deny", [
            "gh pr merge 1", "gh pr merge --squash --auto 1", "gh repo delete o/r --yes",
            "gh pr create --fill && gh pr merge 1", "sudo gh pr merge 1",
            "gh api graphql -f query='mutation { mergePullRequest(input: {}) { clientMutationId } }'",
            "gh api graphql -F query=@merge.graphql -f q='mutation{deleteRef(input:{}){clientMutationId}}'",
            "gh api -X PUT repos/o/r/pulls/1/merge", "gh api -X DELETE repos/o/r/git/refs/heads/main",
            "gh api -X PATCH repos/o/r/git/refs/heads/main -F sha=abc -F force=true",
            "ls | xargs bash -c 'gh pr merge 1'", "echo 1 | xargs -I{} eval 'gh pr merge {}'",
            "if [ -d x ]; then gh pr merge 12 --squash; fi", "while true; do gh pr merge 1; done",
            "timeout 60 bash <<'EOF'\ngh pr merge 1\nEOF", "cat <<'EOF' | sudo bash\ngh pr merge 1\nEOF",
            'git -c core.pager="gh pr merge 1" log', 'git -c credential.helper="!gh pr merge 1" fetch',
        ], config=ON)

    def test_unrecognized_value(self):
        stub = self.stub()
        config = Config(trust_own_issues_and_prs_unrecognized="enabled")
        self.assertTrue(self.reason("gh pr edit 3 -t x", config).endswith(
            '[trust_own_issues_and_prs: value "enabled" not recognized]'))
        self.assertEqual(stub.calls, [])


if __name__ == "__main__":
    unittest.main()
