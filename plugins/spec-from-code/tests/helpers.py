import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Keep the user's git settings (diff.renames, hooks, ...) out of the scratch repositories.
os.environ.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})


def script(*parts):
    return os.path.join(PLUGIN_ROOT, *parts)


def git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
         "-c", "commit.gpgsign=false", "-c", "init.defaultBranch=main", *args],
        cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(content if isinstance(content, bytes) else content.encode("utf-8"))


def read(path):
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def run(path, *args, cwd=None):
    return subprocess.run([sys.executable, path, *args], cwd=cwd, capture_output=True,
                          encoding="utf-8")


def output(result):
    return json.loads(result.stdout) if result.stdout.strip() else None


SPEC_DOC = script("scripts", "spec_doc.py")
TOPICS = ("states", "operations", "transactions", "failures", "retries", "concurrency",
          "screens", "apis", "database", "batches", "integrations")
CODE = "".join("line %d\n" % n for n in range(1, 21))

FEATURE = """
# Checkout

B is behavior.

## Scope <!-- scope -->

- Covers: the charge.

## 前提 <!-- assumptions -->

## States <!-- states -->

### B-001: Order status

Holds `pending` or `paid`.

- Initial: pending
- Transitions: pending to paid
- Evidence: `src/a.ts:1-3`

## Operations <!-- operations -->

### B-002: Charge

Charges the card.

```
## not a heading
- Evidence: not a field
```

- Actor: buyer
- Precondition: pending
- Steps:
  1. Reads the status
  2. Writes the status
- Failures: stays pending
- Retries: none
- Concurrency: two requests can interleave
- Evidence: `src/a.ts:4`
- Evidence: `src/a.ts:5-6`
- Suspected bug: charges twice

## Contracts <!-- contracts -->

## Rules <!-- rules -->

## Intent <!-- intent -->

### I-001: One charge

Meant to charge once.

- Evidence: `src/a.ts:7`
- Status: inferred

## Unknowns <!-- unknowns -->

### U-001: Gateway

Does the gateway deduplicate?

- Ask: unknown
- Related: B-002

## Properties <!-- properties -->

### P-001: Charged at most once

An order is charged at most once.

- Based on: B-002, U-001
- Kind: state-ordering
- Tool: Quint
- Current code: violated by B-002
- Status: candidate

## Coverage <!-- coverage -->

- states: B-001
- operations: B-002
""" + "".join("- %s: none (src/)\n" % t for t in TOPICS[2:])

MAP = """
# Features

A legend.

## Features <!-- features -->

### checkout: Checkout

- Status: present
- Reason: money
- Entry: api GET|POST /orders `src/a.ts:2`
- Order: 1

### login: Login

- Status: present
- Reason: others need it
- Entry: screen Login form `src/a.ts:9`
- Order: 2
"""


class RepoCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.repo = os.path.join(self.tmp, "repo")
        self.scratch = os.path.join(self.tmp, "scratch")
        os.makedirs(self.repo)
        os.makedirs(self.scratch)
        git(self.repo, "init", "-q")
        self.write("src/a.ts", CODE)
        self.commit("init")

    def path(self, rel):
        return os.path.join(self.repo, *rel.split("/"))

    def write(self, rel, content):
        write(self.path(rel), content)

    def commit(self, message="change"):
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", message)
        return git(self.repo, "rev-parse", "HEAD")

    def call(self, *args, code=0, cwd=None):
        result = run(SPEC_DOC, *args, cwd=cwd or self.repo)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return output(result) if code != 2 else result.stderr

    def prepare(self, slug="checkout", *args, **kwargs):
        return self.call("prepare", self.scratch, slug, *args, **kwargs)

    def edit(self, prepared, *replacements):
        text = read(prepared["draft"])
        for old, new in replacements:
            self.assertIn(old, text)
            text = text.replace(old, new, 1)
        write(prepared["draft"], text)

    def fill(self, prepared, *replacements):
        head = re.match(r"---\n.*?\n---\n", read(prepared["draft"]), re.S).group(0)
        write(prepared["draft"], head + (MAP if prepared["kind"] == "map" else FEATURE))
        self.edit(prepared, *replacements)

    def draft(self, *replacements, slug="checkout"):
        prepared = self.prepare(slug)
        self.fill(prepared, *replacements)
        return prepared

    def saved(self, *replacements, slug="checkout"):
        prepared = self.draft(*replacements, slug=slug)
        self.call("finish", prepared["run"])
        return prepared

    def errors(self, *replacements, slug="checkout"):
        prepared = self.draft(*replacements, slug=slug)
        return self.check_errors(prepared)

    def check_errors(self, prepared):
        result = run(SPEC_DOC, "check", prepared["run"], cwd=self.repo)
        self.assertIn(result.returncode, (0, 1), result.stderr)
        errors = output(result)["errors"]
        self.assertEqual(result.returncode, 1 if errors else 0)
        return [e["message"] for e in errors]

    def assertError(self, pattern, *replacements, slug="checkout"):
        messages = self.errors(*replacements, slug=slug)
        self.assertTrue(any(re.search(pattern, m) for m in messages), messages)

    def decide(self, *replacements):
        return self.draft(
            ("- Status: candidate", "- Status: confirmed\n- By: Ann\n- On: 2026-01-02"),
            *replacements)

    def fill_in(self, directory):
        prepared = self.prepare("checkout", "--dir", directory)
        self.fill(prepared)
        self.call("finish", prepared["run"])

    def with_origin(self):
        origin = os.path.join(self.tmp, "origin.git")
        git(self.tmp, "clone", "-q", "--bare", self.repo, origin)
        git(self.repo, "remote", "add", "origin", origin)
        git(self.repo, "fetch", "-q", "origin")
        return git(self.repo, "rev-parse", "HEAD")
