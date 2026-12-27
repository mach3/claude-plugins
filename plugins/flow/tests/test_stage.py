import json
import os
import tempfile
import unittest
from functools import cached_property

from helpers import git, run, run_json, script, write

STAGE = script("scripts", "stage.py")
REPO = "o/r"
PLANNED = "## Summary\n\nx\n\n<!-- implementation-plan:start -->\n## Implementation plan\n<!-- implementation-plan:end -->\n"
MALFORMED = "## Summary\n\n<!-- implementation-plan:start -->\nno end\n"


class StageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = self.tmp.name
        self.origin = os.path.join(base, "origin.git")
        seed = os.path.join(base, "seed")
        git(base, "init", "-q", "--bare", self.origin)
        git(base, "init", "-q", seed)
        self.commit(seed, "a")
        git(seed, "push", "-q", self.origin, "main")
        self.repo = os.path.join(base, "repo")
        git(base, "clone", "-q", self.origin, self.repo)

    @cached_property
    def other(self):
        other = os.path.join(self.tmp.name, "other")
        git(self.tmp.name, "clone", "-q", self.origin, other)
        return other

    def commit(self, repo, name):
        write(os.path.join(repo, name), name)
        git(repo, "add", name)
        git(repo, "commit", "-q", "-m", name)

    def json_file(self, name, data):
        path = os.path.join(self.tmp.name, name)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        return path

    def issue(self, body=PLANNED, **extra):
        return self.json_file("issue.json", dict({"number": 5, "body": body}, **extra))

    def pulls(self, *prs):
        return self.json_file("pulls.json", list(prs))

    def pr(self, number=9, state="open", sha="0" * 40, repo=REPO, merged=False):
        return {"number": number, "html_url": "https://github.com/%s/pull/%d" % (REPO, number),
                "state": state, "merged_at": "2026-01-01T00:00:00Z" if merged else None,
                "head": {"sha": sha, "repo": {"full_name": repo}}}

    def stage(self, *args):
        return run_json(self, STAGE, "--repo", REPO, "--default-branch", "main", *args,
                        cwd=self.repo)

    def branch(self, name="feat/5-x"):
        git(self.repo, "checkout", "-q", "-b", name)

    def push(self, name="feat/5-x"):
        git(self.repo, "push", "-q", "origin", name)

    def assert_stage(self, result, stage, next_step):
        self.assertEqual(result["need"], [])
        self.assertEqual((result["stage"], result["next"]), (stage, next_step))

    def test_output_shape(self):
        r = self.stage()
        self.assertEqual(set(r), {"need", "stage", "next", "missing", "facts"})
        self.assertEqual(set(r["facts"]), {"branch", "default_branch", "issue", "branch_number",
                                           "plan", "dirty", "ahead_of_default", "relation",
                                           "error", "pr"})
        self.assertIsNone(r["missing"])

    def test_detached(self):
        git(self.repo, "checkout", "-q", "--detach")
        self.assert_stage(self.stage(), "detached", {"kind": "manual", "action": "switch_branch"})

    def test_default_branch_without_an_issue(self):
        self.assert_stage(self.stage(), "no_issue", {"kind": "skill", "command": "/flow:issue"})

    def test_default_branch_needs_the_issue_then_reports_planned(self):
        r = self.stage("--issue", "5")
        self.assertEqual(r["need"], [{"flag": "--issue-file",
                                      "url": "https://api.github.com/repos/o/r/issues/5"}])
        self.assertIsNone(r["stage"])
        r = self.stage("--issue", "5", "--issue-file", self.issue())
        self.assert_stage(r, "planned", {"kind": "skill", "command": "/flow:build 5"})

    def test_unplanned(self):
        r = self.stage("--issue", "5", "--issue-file", self.issue(body="## Summary\n"))
        self.assert_stage(r, "unplanned", {"kind": "skill", "command": "/flow:plan 5"})
        self.assertIs(r["facts"]["plan"], False)

    def test_malformed_markers(self):
        r = self.stage("--issue", "5", "--issue-file", self.issue(body=MALFORMED))
        self.assert_stage(r, "unplanned", {"kind": "manual", "action": "fix_issue_markers"})
        self.assertEqual(r["facts"]["plan"], "malformed")

    def test_dirty_default_branch_still_reports_the_issue_stage(self):
        write(os.path.join(self.repo, "wip"), "x")
        r = self.stage("--issue", "5", "--issue-file", self.issue())
        self.assertEqual(r["stage"], "planned")

    def test_fresh_branch_needs_both_inputs_in_one_run(self):
        self.branch()
        r = self.stage()
        self.assertEqual([n["flag"] for n in r["need"]], ["--issue-file", "--pulls-file"])
        self.assertEqual(r["need"][1]["url"], "https://api.github.com/repos/o/r/pulls"
                         "?head=o:feat%2F5-x&state=all&per_page=100")
        r = self.stage("--issue-file", self.issue(), "--pulls-file", self.pulls())
        self.assert_stage(r, "planned", {"kind": "skill", "command": "/flow:build 5"})

    def test_branch_not_named_for_an_issue(self):
        self.branch("worktree-issue-5")
        r = self.stage("--pulls-file", self.pulls())
        self.assert_stage(r, "no_issue", {"kind": "skill", "command": "/flow:issue"})
        self.assertEqual((r["facts"]["issue"], r["facts"]["branch_number"]), (None, 5))

    def test_dirty_fresh_branch_needs_no_input(self):
        self.branch()
        write(os.path.join(self.repo, "new"), "x")
        r = self.stage()
        self.assert_stage(r, "uncommitted", {"kind": "skill", "command": "/flow:commit"})

    def test_unpushed(self):
        self.branch()
        self.commit(self.repo, "b")
        r = self.stage("--pulls-file", self.pulls())
        self.assert_stage(r, "unpushed", {"kind": "manual", "action": "push"})
        self.assertEqual(r["facts"]["relation"], "absent")

    def test_out_of_sync_when_origin_has_a_commit_not_fetched(self):
        self.branch()
        self.commit(self.repo, "b")
        self.push()
        git(self.other, "fetch", "-q")
        git(self.other, "checkout", "-q", "feat/5-x")
        self.commit(self.other, "c")
        git(self.other, "push", "-q", "origin", "feat/5-x")
        r = self.stage("--pulls-file", self.pulls())
        self.assert_stage(r, "out_of_sync", {"kind": "manual", "action": "sync"})
        self.assertEqual(r["facts"]["relation"], "unknown")
        git(self.repo, "fetch", "-q")
        r = self.stage("--pulls-file", self.pulls())
        self.assert_stage(r, "out_of_sync", {"kind": "manual", "action": "sync"})
        self.assertEqual(r["facts"]["relation"], "behind")
        self.commit(self.repo, "d")
        r = self.stage("--pulls-file", self.pulls())
        self.assert_stage(r, "out_of_sync", {"kind": "manual", "action": "sync"})
        self.assertEqual(r["facts"]["relation"], "diverged")

    def test_remote_unreachable(self):
        self.branch()
        self.commit(self.repo, "b")
        git(self.repo, "remote", "set-url", "origin", os.path.join(self.tmp.name, "missing.git"))
        r = self.stage("--pulls-file", self.pulls())
        self.assert_stage(r, "remote_unreachable", {"kind": "manual", "action": "check_remote"})
        self.assertTrue(r["facts"]["error"])

    def test_no_pr_ignores_closed_and_fork_pull_requests(self):
        self.branch()
        self.commit(self.repo, "b")
        self.push()
        r = self.stage("--pulls-file", self.pulls(self.pr(number=3, state="closed"),
                                                  self.pr(number=4, repo="fork/r")))
        self.assert_stage(r, "no_pr", {"kind": "skill", "command": "/flow:pr"})
        self.assertEqual(r["facts"]["pr"]["number"], 3)

    def test_newest_pull_request_when_none_is_open(self):
        self.branch()
        self.commit(self.repo, "b")
        self.push()
        r = self.stage("--pulls-file", self.pulls(self.pr(number=3, state="closed"),
                                                  self.pr(number=7, state="closed")))
        self.assertEqual(r["facts"]["pr"]["number"], 7)

    def test_pr_open(self):
        self.branch()
        self.commit(self.repo, "b")
        self.push()
        r = self.stage("--pulls-file", self.pulls(self.pr(number=12, state="closed"),
                                                  self.pr(number=9)))
        self.assert_stage(r, "pr_open", {"kind": "skill", "command": "/flow:review 9"})
        self.assertEqual(r["facts"]["pr"], {"number": 9, "state": "open",
                                            "url": "https://github.com/o/r/pull/9"})

    def test_merged_after_a_merge_commit(self):
        self.branch()
        self.commit(self.repo, "b")
        self.push()
        head = git(self.repo, "rev-parse", "HEAD")
        git(self.other, "fetch", "-q")
        git(self.other, "merge", "-q", "--no-ff", "-m", "merge", "origin/feat/5-x")
        git(self.other, "push", "-q", "origin", "main")
        git(self.repo, "fetch", "-q")
        r = self.stage("--issue-file", self.issue(), "--pulls-file",
                       self.pulls(self.pr(state="closed", sha=head, merged=True)))
        self.assert_stage(r, "merged", {"kind": "manual", "action": "done"})

    def test_build_plan_missing_is_skippable(self):
        r = self.stage("--for", "build", "--issue", "5", "--issue-file",
                       self.issue(body="## Summary\n"))
        self.assertEqual(r["missing"], [{"step": "plan", "skippable": True,
                                         "next": {"kind": "skill", "command": "/flow:plan 5"}}])
        self.assertIsNone(r["facts"]["branch"])

    def test_build_malformed_markers_are_not_skippable(self):
        r = self.stage("--for", "build", "--issue", "5", "--issue-file", self.issue(body=MALFORMED))
        self.assertEqual([(m["step"], m["skippable"]) for m in r["missing"]], [("plan", False)])

    def test_build_with_a_plan_and_without_the_file(self):
        self.assertEqual(self.stage("--for", "build", "--issue", "5", "--issue-file",
                                    self.issue())["missing"], [])
        r = self.stage("--for", "build", "--issue", "5")
        self.assertEqual([n["flag"] for n in r["need"]], ["--issue-file"])
        self.assertIsNone(r["missing"])

    def test_pr_on_the_default_branch_stops_at_the_task_branch(self):
        write(os.path.join(self.repo, "wip"), "x")
        r = self.stage("--for", "pr", "--issue", "5")
        self.assertEqual(r["need"], [])
        self.assertEqual([m["step"] for m in r["missing"]], ["task_branch"])

    def test_task_branch_stops_pr_and_revise_on_the_default_branch_or_a_detached_head(self):
        stop = [{"step": "task_branch", "skippable": False,
                 "next": {"kind": "manual", "action": "switch_branch"}}]
        for skill in ("pr", "revise"):
            self.assertEqual(self.stage("--for", skill)["missing"], stop)
        git(self.repo, "checkout", "-q", "--detach")
        for skill in ("pr", "revise"):
            self.assertEqual(self.stage("--for", skill)["missing"], stop)

    def test_pr_malformed_markers_are_not_skippable(self):
        self.branch()
        self.commit(self.repo, "b")
        self.push()
        r = self.stage("--for", "pr", "--issue-file", self.issue(body=MALFORMED))
        self.assertEqual(r["missing"], [{"step": "plan", "skippable": False,
                                         "next": {"kind": "manual", "action": "fix_issue_markers"}}])

    def test_pr_reports_every_missing_step_in_order(self):
        self.branch()
        self.commit(self.repo, "b")
        write(os.path.join(self.repo, "wip"), "x")
        r = self.stage("--for", "pr")
        self.assertEqual([n["flag"] for n in r["need"]], ["--issue-file"])
        r = self.stage("--for", "pr", "--issue-file", self.issue(body="## Summary\n"))
        self.assertEqual([(m["step"], m["skippable"]) for m in r["missing"]],
                         [("plan", True), ("commit", True), ("push", False)])

    def test_pr_never_skips_a_branch_that_differs_from_origin(self):
        self.branch("chore/x")
        self.commit(self.repo, "b")
        self.push("chore/x")
        self.commit(self.repo, "c")
        self.assertEqual([(m["step"], m["skippable"]) for m in self.stage("--for", "pr")["missing"]],
                         [("push", False)])
        git(self.other, "fetch", "-q")
        git(self.other, "checkout", "-q", "chore/x")
        self.commit(self.other, "d")
        git(self.other, "push", "-q", "origin", "chore/x")
        git(self.repo, "fetch", "-q")
        self.assertEqual([(m["step"], m["skippable"]) for m in self.stage("--for", "pr")["missing"]],
                         [("sync", False)])
        git(self.repo, "remote", "set-url", "origin", os.path.join(self.tmp.name, "missing.git"))
        self.assertEqual([(m["step"], m["skippable"]) for m in self.stage("--for", "pr")["missing"]],
                         [("remote", False)])

    def test_pr_ready_on_a_branch_without_an_issue(self):
        self.branch("chore/cleanup")
        self.commit(self.repo, "b")
        self.push("chore/cleanup")
        r = self.stage("--for", "pr")
        self.assertEqual((r["need"], r["missing"]), ([], []))

    def test_revise_unpushed_commits_are_skippable(self):
        self.branch()
        self.commit(self.repo, "b")
        self.push()
        self.commit(self.repo, "c")
        r = self.stage("--for", "revise")
        self.assertEqual(r["missing"], [{"step": "push", "skippable": True,
                                         "next": {"kind": "manual", "action": "push"}}])

    def test_revise_absent_and_behind_are_not_skippable(self):
        self.branch()
        self.commit(self.repo, "b")
        self.assertEqual([(m["step"], m["skippable"]) for m in self.stage("--for", "revise")["missing"]],
                         [("push", False)])
        self.push()
        git(self.other, "fetch", "-q")
        git(self.other, "checkout", "-q", "feat/5-x")
        self.commit(self.other, "c")
        git(self.other, "push", "-q", "origin", "feat/5-x")
        git(self.repo, "fetch", "-q")
        self.assertEqual([(m["step"], m["skippable"]) for m in self.stage("--for", "revise")["missing"]],
                         [("sync", False)])

    def test_revise_diverged_and_unreachable_are_not_skippable(self):
        self.branch()
        self.commit(self.repo, "b")
        self.push()
        git(self.other, "fetch", "-q")
        git(self.other, "checkout", "-q", "feat/5-x")
        self.commit(self.other, "c")
        git(self.other, "push", "-q", "origin", "feat/5-x")
        r = self.stage("--for", "revise")
        self.assertEqual(r["facts"]["relation"], "unknown")
        self.assertEqual([(m["step"], m["skippable"]) for m in r["missing"]], [("sync", False)])
        git(self.repo, "fetch", "-q")
        self.commit(self.repo, "d")
        r = self.stage("--for", "revise")
        self.assertEqual(r["facts"]["relation"], "diverged")
        self.assertEqual([(m["step"], m["skippable"]) for m in r["missing"]], [("sync", False)])
        git(self.repo, "remote", "set-url", "origin", os.path.join(self.tmp.name, "missing.git"))
        r = self.stage("--for", "revise")
        self.assertEqual(r["missing"], [{"step": "remote", "skippable": False,
                                         "next": {"kind": "manual", "action": "check_remote"}}])

    def test_pull_request_as_the_issue_exits_3(self):
        r = run(STAGE, "--repo", REPO, "--for", "build", "--issue", "5", "--issue-file",
                self.issue(pull_request={}), cwd=self.repo)
        self.assertEqual(r.returncode, 3)
        self.assertEqual(r.stdout, "")

    def test_api_error_exits_1(self):
        path = self.json_file("error.json", {"message": "Not Found"})
        r = run(STAGE, "--repo", REPO, "--default-branch", "main", "--issue", "5",
                "--issue-file", path, cwd=self.repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("Not Found", r.stderr)

    def test_unset_origin_head_does_not_matter(self):
        git(self.repo, "remote", "set-head", "origin", "--delete")
        self.branch()
        self.commit(self.repo, "b")
        r = self.stage("--pulls-file", self.pulls())
        self.assert_stage(r, "unpushed", {"kind": "manual", "action": "push"})
        self.assertEqual(r["facts"]["default_branch"], "main")
        self.assertEqual([m["step"] for m in self.stage("--for", "revise")["missing"]], ["push"])

    def test_usage_errors_exit_2(self):
        self.assertEqual(run(STAGE, "--repo", "nope", cwd=self.repo).returncode, 2)
        self.assertEqual(run(STAGE, "--repo", REPO, "--for", "build", cwd=self.repo).returncode, 2)
        self.assertEqual(run(STAGE, "--repo", REPO, "--for", "pr", cwd=self.repo).returncode, 2)

    def test_outside_a_repository(self):
        r = run(STAGE, "--repo", REPO, "--default-branch", "main", cwd=self.tmp.name)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout, "")


if __name__ == "__main__":
    unittest.main()
