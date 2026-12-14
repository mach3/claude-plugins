#!/usr/bin/env python3
"""Tell where the work stands in the flow, and what a flow skill still lacks.

usage: stage.py --repo OWNER/NAME [--default-branch NAME] [--for build|pr|revise]
                [--issue N] [--issue-file F] [--pulls-file F]
  Run inside the repository. --default-branch is the repository's default branch
  as GitHub reports it; every run but --for build requires it. GitHub data comes
  only from the files given:
    --issue-file  the REST response of GET /repos/OWNER/NAME/issues/N
    --pulls-file  the REST response of
                  GET /repos/OWNER/NAME/pulls?head=OWNER:<branch>&state=all&per_page=100
  The issue is --issue, else the issue the branch is named for (<type>/<N>-...).
  Without --for, it finds the stage for /flow:next. With --for, it checks the
  prerequisites of that skill instead; --for build reads no branch state and
  requires --issue.

Prints one JSON object:
  need     [{flag, url}]: every input this evaluation needs and was not given.
           Fetch each url into a file and run again adding "<flag> <file>".
           While it is non-empty, stage, next and missing are null
  stage    without --for: detached, merged, unplanned, planned, no_issue,
           uncommitted, unpushed, out_of_sync, remote_unreachable, no_pr or
           pr_open; else null
  next     without --for: {kind: "skill", command} or {kind: "manual", action},
           action being switch_branch, push, sync, check_remote,
           fix_issue_markers or done; else null
  missing  with --for: [{step, next, skippable}] in the skill's prerequisite
           order, step being task_branch, plan, commit, push, sync or remote;
           empty when the skill may proceed; else null
  facts    branch, default_branch, issue, branch_number (a number in the branch
           name), plan (true, false, "malformed" or null), dirty,
           ahead_of_default, relation, error, pr ({number, url, state} of the
           open pull request, else the newest one); null when not read
Exits 1 with a message outside a git repository, on an input file that is not
JSON or is an API error, when origin/<default> has not been fetched, or when a
rule needs HEAD and there is no commit yet; 3 when --issue-file holds a
pull request; 2 on usage errors.
"""
import argparse
import json
import re
import sys
from collections import namedtuple
from functools import cached_property
from urllib.parse import quote

from branch_ids import parse as parse_branch
from branch_sync import out as git, sync
from issue_body import InputError, NotAnIssue, api_message, extract_body, load_json
from issue_body import read as read_body

REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
API = "https://api.github.com/repos/"

Requirement = namedtuple("Requirement", "name skippable skippable_relations",
                         defaults=(False, frozenset()))
REQUIREMENTS = {
    "build": (Requirement("plan", skippable=True),),
    "pr": (Requirement("task_branch"), Requirement("plan", skippable=True),
           Requirement("commit", skippable=True), Requirement("relation")),
    "revise": (Requirement("task_branch"),
               Requirement("relation", skippable_relations=frozenset({"ahead"}))),
}

RelationProblem = namedtuple("RelationProblem", "step stage action")
RELATION_PROBLEMS = {
    "push": RelationProblem("push", "unpushed", "push"),
    "sync": RelationProblem("sync", "out_of_sync", "sync"),
    "remote": RelationProblem("remote", "remote_unreachable", "check_remote"),
}


def skill(command):
    return {"kind": "skill", "command": command}


def manual(action):
    return {"kind": "manual", "action": action}


class Local:
    def __init__(self, default):
        self.default = default

    @cached_property
    def branch(self):
        return git("symbolic-ref", "--quiet", "--short", "HEAD")

    @cached_property
    def head(self):
        head = git("rev-parse", "--verify", "--quiet", "HEAD")
        if head is None:
            raise InputError("HEAD has no commit yet")
        return head

    @cached_property
    def dirty(self):
        return bool(git("status", "--porcelain"))

    @cached_property
    def ahead(self):
        # Read HEAD first: without a commit rev-list fails too, and the error below
        # would wrongly blame a missing origin/<default>.
        self.head
        count = git("rev-list", "--count", "refs/remotes/origin/%s..HEAD" % self.default)
        if count is None:
            raise InputError("origin/%s is not in the local repository; fetch it first"
                             % self.default)
        return int(count)

    @cached_property
    def sync(self):
        return sync()


def read_issue(path):
    parsed = read_body(extract_body(load_json(path), issue_only=True))
    if "markers" in parsed["warnings"]:
        return "malformed"
    return parsed["plan"] is not None


def read_pulls(path, repo):
    data = load_json(path)
    if not isinstance(data, list):
        raise InputError("%s is not a list of pull requests: %s" % (path, api_message(data)))
    own = [p for p in data
           if ((p.get("head") or {}).get("repo") or {}).get("full_name", "").lower()
           == repo.lower()]
    return sorted(own, key=lambda p: p["number"], reverse=True)


def pr_fact(pulls):
    if not pulls:
        return None
    chosen = next((p for p in pulls if p["state"] == "open"), pulls[0])
    return {"number": chosen["number"], "url": chosen.get("html_url"), "state": chosen["state"]}


def relation_problem(state):
    relation = state["relation"]
    if relation == "equal":
        return None
    if relation in ("ahead", "absent"):
        return RELATION_PROBLEMS["push"]
    if relation in ("behind", "diverged") or state["remote_head"]:
        return RELATION_PROBLEMS["sync"]
    return RELATION_PROBLEMS["remote"]


def plan_next(plan, issue):
    if plan == "malformed":
        return manual("fix_issue_markers")
    return skill("/flow:plan %d" % issue)


class Evaluation:
    def __init__(self, args, local):
        self.args = args
        self.local = local
        self.facts = dict.fromkeys(("branch", "default_branch", "issue", "branch_number", "plan",
                                    "dirty", "ahead_of_default", "relation", "error", "pr"))
        self.facts["issue"] = args.issue
        self.need = []
        self.pulls = None

    def require(self, flag, url):
        given = getattr(self.args, flag.lstrip("-").replace("-", "_"))
        if given is None:
            self.need.append({"flag": flag, "url": url})
        return given

    def issue_url(self):
        return "%s%s/issues/%d" % (API, self.args.repo, self.facts["issue"])

    def pulls_url(self):
        owner = self.args.repo.split("/")[0]
        return "%s%s/pulls?head=%s:%s&state=all&per_page=100" % (
            API, self.args.repo, owner, quote(self.local.branch, safe=""))

    def read_branch(self):
        branch = self.local.branch
        self.facts["branch"] = branch
        if branch is not None:
            ids = parse_branch(branch)
            self.facts["branch_number"] = ids["issue"]
            if self.facts["issue"] is None:
                self.facts["issue"] = ids["linked_issue"]
        return branch

    def read_plan(self):
        path = self.require("--issue-file", self.issue_url())
        if path is not None:
            self.facts["plan"] = read_issue(path)

    def read_relation(self):
        state = self.local.sync
        self.facts["relation"] = state["relation"]
        self.facts["error"] = state["error"]
        return relation_problem(state)

    def on_default(self):
        default = self.local.default
        self.facts["default_branch"] = default
        return self.local.branch == default

    def dirty(self):
        self.facts["dirty"] = self.local.dirty
        return self.facts["dirty"]

    def ahead(self):
        self.facts["ahead_of_default"] = self.local.ahead
        return self.facts["ahead_of_default"]

    def stage(self):
        if self.read_branch() is None:
            return "detached", manual("switch_branch")
        on_default = self.on_default()
        dirty = self.dirty()
        not_started = on_default or (not dirty and self.ahead() == 0)
        if not_started and self.facts["issue"] is not None:
            self.read_plan()
        if not on_default and not dirty:
            path = self.require("--pulls-file", self.pulls_url())
            if path is not None:
                self.pulls = read_pulls(path, self.args.repo)
                self.facts["pr"] = pr_fact(self.pulls)
        if self.need:
            return None

        issue = self.facts["issue"]
        if self.pulls and any(p.get("merged_at") and p["head"]["sha"] == self.local.head
                              for p in self.pulls):
            return "merged", manual("done")
        if not_started:
            if issue is None:
                return "no_issue", skill("/flow:issue")
            if self.facts["plan"] is True:
                return "planned", skill("/flow:build %d" % issue)
            return "unplanned", plan_next(self.facts["plan"], issue)
        if dirty:
            return "uncommitted", skill("/flow:commit")
        problem = self.read_relation()
        if problem:
            return problem.stage, manual(problem.action)
        if self.facts["pr"] is None or self.facts["pr"]["state"] != "open":
            return "no_pr", skill("/flow:pr")
        return "pr_open", skill("/flow:gate")

    def missing(self, skill_name):
        rows = REQUIREMENTS[skill_name]
        names = [row.name for row in rows]
        if "task_branch" in names and (self.read_branch() is None or self.on_default()):
            return [{"step": "task_branch", "next": manual("switch_branch"), "skippable": False}]
        if "plan" in names and self.facts["issue"] is not None:
            self.read_plan()
        if self.need:
            return None

        entries = []
        for row in rows:
            if row.name == "plan" and self.facts["issue"] is not None and self.facts["plan"] is not True:
                entries.append({"step": "plan", "next": plan_next(self.facts["plan"], self.facts["issue"]),
                                "skippable": row.skippable and self.facts["plan"] is False})
            elif row.name == "commit" and self.dirty():
                entries.append({"step": "commit", "next": skill("/flow:commit"),
                                "skippable": row.skippable})
            elif row.name == "relation":
                problem = self.read_relation()
                if problem:
                    entries.append({"step": problem.step, "next": manual(problem.action),
                                    "skippable": self.facts["relation"] in row.skippable_relations})
        return entries


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="stage.py")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--default-branch")
    parser.add_argument("--for", dest="skill", choices=sorted(REQUIREMENTS))
    parser.add_argument("--issue", type=int)
    parser.add_argument("--issue-file")
    parser.add_argument("--pulls-file")
    args = parser.parse_args(argv)
    if not REPO.match(args.repo):
        parser.error("--repo must be OWNER/NAME")
    if args.skill == "build" and args.issue is None:
        parser.error("--for build requires --issue")
    if args.skill != "build" and not args.default_branch:
        parser.error("--default-branch is required unless --for build")
    return args


def evaluate(args, local):
    ev = Evaluation(args, local)
    stage = next_step = missing = None
    if args.skill is None:
        found = ev.stage()
        if found is not None:
            stage, next_step = found
    else:
        missing = ev.missing(args.skill)
    return {"need": ev.need, "stage": stage, "next": next_step, "missing": missing,
            "facts": ev.facts}


def main(argv):
    args = parse_args(argv[1:])
    if git("rev-parse", "--show-toplevel") is None:
        sys.stderr.write("stage.py: not inside a git repository\n")
        return 1
    try:
        result = evaluate(args, Local(args.default_branch))
    except NotAnIssue as e:
        sys.stderr.write("stage.py: %s\n" % e)
        return 3
    except (InputError, OSError) as e:
        sys.stderr.write("stage.py: %s\n" % e)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
