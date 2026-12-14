#!/usr/bin/env python3
"""Read GitHub issue bodies written with Japanese or English headings.

usage:
  issue_body.py extract [--issue] RESPONSE.json OUT.md
      Write the "body" of a REST API response (an issue or a pull request) to
      OUT.md byte for byte; a null body becomes an empty file. Exits 1 when the
      response has no "body", such as an API error. With --issue, exits 3
      without writing when the response is a pull request: the issues endpoint
      also serves pull requests, marked by a "pull_request" key.
  issue_body.py read BODY.md
      Print the body's structure as JSON:
        heading_set          "ja" or "en" when at least two "## " headings
                             outside the plan block match that set and
                             outnumber the other set's; else null
        language             heading_set, else "ja" when the text has kana,
                             else "en"; null for an empty body
        sections             [{key, heading, text}] for each "## " heading
                             outside the plan block; key is null when unknown.
                             "### " headings there stay in the parent's text
        completion_criteria  [{text, checked}] for the list items of the
                             completion-criteria section (checked is null
                             without a checkbox); null without that section,
                             or when it has text but no top-level list item
        plan                 null, or {text, sections: [{key, heading, text}]}
                             for the "### " headings inside the plan block
        warnings             ["markers"] when the plan markers are not zero or
                             one matched pair; plan is then null
  issue_body.py heading-set ISSUES.json
      Given the REST list of recent issues, newest first, print
      {heading_set, issue, by}: the heading_set of the newest issue that has
      one (by "headings"), else the language of the newest non-empty issue (by
      "language"), else nulls. Pull requests in the list are skipped.
"""
import json
import re
import sys

from merge_issue_plan import END, START, find_plan_block

HEADINGS = (
    ("summary", 2, ["概要"], ["Summary"]),
    ("background", 2, ["背景・経緯"], ["Background"]),
    ("priority", 2, ["優先度"], ["Priority"]),
    ("changes", 2, ["対応内容"], ["Changes"]),
    ("out_of_scope", 2, ["対象外"], ["Out of scope"]),
    ("completion_criteria", 2, ["完了条件"], ["Completion criteria", "Acceptance criteria"]),
    ("verification", 2, ["検証方法"], ["Verification"]),
    ("notes", 2, ["補足"], ["Notes"]),
    ("plan", 2, ["実装計画"], ["Implementation plan"]),
    ("approach", 3, ["方針"], ["Approach"]),
    ("decisions", 3, ["確定した判断"], ["Decisions"]),
    ("files", 3, ["変更対象"], ["Files", "Files to change", "Change targets", "Changes"]),
    ("steps", 3, ["実装手順"], ["Steps"]),
    ("tests", 3, ["テスト・検証"], ["Tests and verification", "Testing and verification"]),
    ("risks", 3, ["リスクと対策"], ["Risks", "Risks and mitigations"]),
)
LOOKUP = {}
for _key, _level, _ja, _en in HEADINGS:
    for _name in _ja:
        LOOKUP[(_level, _name)] = (_key, "ja")
    for _name in _en:
        LOOKUP[(_level, _name.casefold())] = (_key, "en")

FENCE = re.compile(r"^\s{0,3}(```|~~~)")
ITEM = re.compile(r"^ {0,1}(?:[-*+]|\d+[.)])\s+(?:\[([ xX])\]\s+)?(.*\S)")
KANA = re.compile(r"[぀-ヿ]")


class InputError(Exception):
    pass


class NotAnIssue(Exception):
    pass


def classify(level, heading):
    found = LOOKUP.get((level, heading)) or LOOKUP.get((level, heading.casefold()))
    return found or (None, None)


def split_sections(text, level):
    marker = "#" * level + " "
    sections, fenced = [], False
    for line in text.split("\n"):
        if FENCE.match(line):
            fenced = not fenced
        if not fenced and line.startswith(marker):
            heading = line[len(marker):].strip()
            sections.append((heading, []))
        elif sections:
            sections[-1][1].append(line)
    return [{"key": classify(level, heading)[0], "heading": heading,
             "text": "\n".join(lines).strip("\n")} for heading, lines in sections]


def criteria(text):
    items = []
    for line in text.split("\n"):
        m = ITEM.match(line)
        if m:
            box = m.group(1)
            items.append({"text": m.group(2), "checked": None if box is None else box != " "})
    return items if items or not text.strip() else None


def plan_block(body):
    try:
        span = find_plan_block(body)
    except ValueError:
        return body, None, ["markers"]
    if span is None:
        return body, None, []
    start, end = span
    return (body[:start] + body[end:],
            body[start + len(START):end - len(END)].strip("\n"), [])


def read(body):
    outside, block, warnings = plan_block(body)
    sections = split_sections(outside, 2)
    counts = {"ja": 0, "en": 0}
    for s in sections:
        lang = classify(2, s["heading"])[1]
        if lang:
            counts[lang] += 1
    best = max(counts, key=counts.get)
    heading_set = best if counts[best] >= 2 and counts[best] > min(counts.values()) else None
    if heading_set:
        language = heading_set
    elif body.strip():
        language = "ja" if KANA.search(body) else "en"
    else:
        language = None
    found = [s for s in sections if s["key"] == "completion_criteria"]
    return {
        "heading_set": heading_set,
        "language": language,
        "sections": sections,
        "completion_criteria": criteria(found[0]["text"]) if found else None,
        "plan": None if block is None else {"text": block,
                                            "sections": split_sections(block, 3)},
        "warnings": warnings,
    }


def heading_set(issues):
    if not isinstance(issues, list):
        raise InputError("expected a list of issues: %s" % api_message(issues))
    issues = [i for i in issues if isinstance(i, dict) and "pull_request" not in i]
    parsed = [(i.get("number"), read(i.get("body") or "")) for i in issues]
    for number, r in parsed:
        if r["heading_set"]:
            return {"heading_set": r["heading_set"], "issue": number, "by": "headings"}
    for number, r in parsed:
        if r["language"]:
            return {"heading_set": r["language"], "issue": number, "by": "language"}
    return {"heading_set": None, "issue": None, "by": None}


def api_message(data):
    if isinstance(data, dict) and "message" in data:
        return data["message"]
    return "unexpected JSON"


def extract_body(response, issue_only=False):
    """The body of an issue or pull-request response, "" when it is null."""
    if not isinstance(response, dict) or "body" not in response:
        raise InputError("the response has no body: %s" % api_message(response))
    if issue_only and "pull_request" in response:
        raise NotAnIssue("#%s is a pull request, not an issue" % response.get("number"))
    return response["body"] or ""


def extract(response, out, issue_only=False):
    body = extract_body(response, issue_only)
    with open(out, "w", encoding="utf-8", newline="") as f:
        f.write(body)


def load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except ValueError as e:
        raise InputError("%s is not JSON: %s" % (path, e))


def main(argv):
    args = argv[1:]
    try:
        if args[:1] == ["extract"] and len(args) == 3:
            extract(load_json(args[1]), args[2])
            return 0
        if args[:2] == ["extract", "--issue"] and len(args) == 4:
            extract(load_json(args[2]), args[3], issue_only=True)
            return 0
        if args[:1] == ["read"] and len(args) == 2:
            with open(args[1], encoding="utf-8", newline="") as f:
                result = read(f.read())
        elif args[:1] == ["heading-set"] and len(args) == 2:
            result = heading_set(load_json(args[1]))
        else:
            sys.stderr.write("usage: issue_body.py extract [--issue] RESPONSE.json OUT.md | "
                             "read BODY.md | heading-set ISSUES.json\n")
            return 2
    except NotAnIssue as e:
        sys.stderr.write("issue_body.py: %s\n" % e)
        return 3
    except (InputError, OSError) as e:
        sys.stderr.write("issue_body.py: %s\n" % e)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
