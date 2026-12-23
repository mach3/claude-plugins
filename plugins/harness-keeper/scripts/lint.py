#!/usr/bin/env python3
"""Run harness-keeper's deterministic checks on the project layer and write one report.

usage:
  lint.py
      Lint the project layer of the current directory's git toplevel (or of the current
      directory outside git), write a report under .claude/harness-keeper/reports/ and print
      {"json": <abs path>, "markdown": <abs path>, "counts": {"error", "warning", "info"}}.

Exit codes: 0 when the report has no error finding; 1 when it has one; 2 when no report was
written (a usage error, the root's .claude is the user's config directory, the project layer
could not be read, or the report could not be written), with the cause on stderr.

No project command is run: the only external program is git, for read-only calls.
"""
import sys

# The plugin's hook allows `python3 <script>` only, so -B cannot be passed; without this,
# importing the checks writes __pycache__ into the installed plugin.
sys.dont_write_bytecode = True

import json  # noqa: E402
import os  # noqa: E402
import traceback  # noqa: E402

import report  # noqa: E402
from lint_checks import REGISTRY  # noqa: E402
from lint_checks.harness import Harness, Skip, config_dir  # noqa: E402


def run_checks(harness):
    coverage, findings = [], []
    for check, function in REGISTRY:
        try:
            found = function(harness)
        except Skip as e:
            coverage.append({"check": check, "status": "skipped", "reason": str(e)})
            continue
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            coverage.append({"check": check, "status": "skipped",
                             "reason": "crashed: %s: %s" % (type(e).__name__, e)})
            continue
        coverage.append({"check": check, "status": "ran"})
        findings.extend(found)
    return coverage, findings


def build_draft(harness):
    coverage, findings = run_checks(harness)
    return {
        "producer": "lint",
        "scope": {"in_git": harness.in_git, "files": harness.files,
                  "skipped": harness.skipped, "transcripts": harness.transcripts},
        "coverage": coverage,
        "findings": findings,
    }


def project_root(cwd=None):
    """(root, in_git) of the project layer to check; ValueError when the root's .claude is the
    user's config directory."""
    root, in_git = report.reports_root(cwd)
    project_config = os.path.realpath(os.path.join(root, ".claude"))
    if project_config == config_dir():
        raise ValueError("%s is the user's config directory" % project_config)
    return root, in_git


def fail(message):
    print("harness-keeper: %s" % message, file=sys.stderr)
    return 2


def main(argv, cwd=None):
    try:
        return _main(argv, cwd)
    except Exception as e:
        traceback.print_exc(file=sys.stderr)
        return fail("lint stopped before writing a report: %s: %s" % (type(e).__name__, e))


def _main(argv, cwd):
    if argv:
        return fail("lint takes no arguments (usage: lint.py)")
    try:
        root, in_git = project_root(cwd)
    except ValueError as e:
        return fail("%s; lint checks a project layer only" % e)
    try:
        harness = Harness(root, in_git)
    except OSError as e:
        return fail("cannot read the project layer: %s" % e)
    draft = build_draft(harness)
    try:
        written = report.write_report(draft, cwd=root)
    except report.InvalidDraft as e:
        for problem in e.problems:
            print(problem, file=sys.stderr)
        return fail("lint built an invalid report; nothing was written")
    except OSError as e:
        return fail("cannot write the report: %s" % e)
    counts = {s: sum(1 for x in written["findings"] if x["severity"] == s)
              for s in report.ENUMS["severity"]}
    try:
        if sys.stdout is None:
            raise OSError("stdout is closed")
        print(json.dumps({"json": written["json"], "markdown": written["markdown"],
                          "counts": counts}), flush=True)
    except Exception:
        for path in (written["json"], written["markdown"]):
            os.remove(path)
        raise
    suggestion = report.gitignore_suggestion(root)
    if suggestion:
        try:
            print(suggestion, file=sys.stderr)
        except OSError:
            pass
    return 1 if counts["error"] else 0


if __name__ == "__main__":
    status = main(sys.argv[1:])
    try:
        if sys.stdout is not None:
            sys.stdout.flush()
    except OSError:
        # The interpreter flushes stdout again at exit and turns a second failure into exit
        # status 120; pointing the descriptor at /dev/null lets status 2 stand.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    sys.exit(status)
