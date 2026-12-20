"""S1–S5: files that do not parse, settings against the schema snapshot, frontmatter,
missing @imports and links, and /commands the project layer cannot resolve."""
import json
import os
import re
from urllib.parse import unquote

import report

from .harness import (AGENT, COMMAND, SETTINGS, SKILL, finding, join_path, json_quote,
                      load_json)

SCHEMA = os.path.join(report.PLUGIN_ROOT, "schemas", "claude-code-settings.json")

# From https://code.claude.com/docs/en/slash-commands (built-in commands), 2026-12.
BUILTIN_COMMANDS = frozenset("""
add-dir agents bashes btw bug clear code-review compact config context cost doctor effort exit
export fast feedback help hooks ide init install-github-app install-slack-app login logout loop
mcp memory model output-style permissions plan plugin pr-comments privacy-settings release-notes
reload-plugins remote-control resume review rewind sandbox schedule security-review simplify
skills stats status statusline tasks terminal-setup theme todos upgrade usage vim
""".split())
ROOT_DIRS = frozenset("tmp usr etc var dev opt bin home Users".split())
COMMAND_REF = re.compile(r"^/([A-Za-z0-9][A-Za-z0-9_-]*)(?::([A-Za-z0-9][A-Za-z0-9_-]*))?$")
LINK = re.compile(r"!?\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
BAD_NAME = re.compile(r"[<>\x00-\x1f\x7f]")
FRONTMATTER_KEY = re.compile(r"^([A-Za-z0-9_-]+):(.*)$")


def s1(h):
    out = []
    for rel in h.undecodable:
        out.append(finding("S1", "error", "File is not valid UTF-8", [(rel, None, "")],
                           "%s could not be decoded as UTF-8, so Claude Code cannot read it." % rel,
                           "Save the file as UTF-8."))
    for rel, parsed in sorted(h.json.items()):
        if parsed.state == "ok":
            continue
        line = parsed.line
        text = h.text[rel].split("\n")[line - 1].strip() if line else ""
        if parsed.state == "trailing":
            out.append(finding("S1", "warning", "JSON has trailing commas", [(rel, line, text)],
                               "%s parses only once trailing commas are removed." % rel,
                               "Remove the trailing commas so any JSON parser reads it."))
        else:
            out.append(finding("S1", "error", "JSON does not parse", [(rel, line, text)],
                               "%s is not valid JSON." % rel, "Fix the syntax at the quoted line."))
    return out


_schema = None


def schema():
    global _schema
    if _schema is None:
        with open(SCHEMA, encoding="utf-8") as f:
            _schema = json.load(f)
    return _schema


TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
}


def _resolve(node):
    while isinstance(node, dict) and "$ref" in node:
        ref = node["$ref"]
        if not ref.startswith("#/$defs/"):
            return {}
        node = schema()["$defs"].get(ref[len("#/$defs/"):], {})
    return node


def validate(value, node, path, top=False):
    node = _resolve(node)
    if not isinstance(node, dict):
        return []
    if node.get("not") == {}:
        return [("warning", json_quote(path, value), "no value is allowed here")]
    if "anyOf" in node:
        for branch in node["anyOf"]:
            if not validate(value, branch, path):
                break
        else:
            return [("warning", json_quote(path, value), "matches none of the allowed forms")]
    types = node.get("type")
    if types is not None:
        names = types if isinstance(types, list) else [types]
        if not any(TYPES.get(t, lambda v: True)(value) for t in names):
            return [("error", json_quote(path, value), "must be %s" % " or ".join(names))]
    problems = []
    if "enum" in node and value not in node["enum"]:
        problems.append(("warning", json_quote(path, value), "is not one of the known values"))
    if "const" in node and value != node["const"]:
        problems.append(("warning", json_quote(path, value), "must be %r" % (node["const"],)))
    if "pattern" in node and isinstance(value, str):
        try:
            if not re.search(node["pattern"], value):
                problems.append(("warning", json_quote(path, value),
                                 "does not match the expected form"))
        except re.error:
            pass
    if isinstance(value, dict):
        props = node.get("properties", {})
        for key in node.get("required", []):
            if key not in value:
                problems.append(("error", join_path(path, key), "is required"))
        extra = node.get("additionalProperties", True)
        for key, item in value.items():
            where = join_path(path, key)
            if key in props:
                problems += validate(item, props[key], where)
            elif top or extra is False:
                problems.append(("warning", where, "is not a known key"))
            elif isinstance(extra, dict):
                problems += validate(item, extra, where)
    if isinstance(value, list) and isinstance(node.get("items"), dict):
        for item in value:
            problems += validate(item, node["items"], path)
    return problems


def s2(h):
    out = []
    for rel in SETTINGS:
        value = h.json_value(rel)
        if value is None:
            continue
        seen = set()
        problems = validate(value, schema(), "", top=True)
        for severity, quote, message in sorted(problems, key=lambda p: p[0] != "error"):
            if report.normalize_quote(quote) in seen:
                continue
            seen.add(report.normalize_quote(quote))
            out.append(finding(
                "S2", severity, "Setting does not match the settings schema", [(rel, None, quote)],
                "In the bundled schemastore snapshot, the quoted setting %s." % message,
                "Correct the setting, or remove it if Claude Code no longer uses it. "
                "An unknown key may be newer than the snapshot."))
    return out


def _frontmatter_keys(md):
    keys = {}
    for i, line in enumerate(md.frontmatter or []):
        m = FRONTMATTER_KEY.match(line)
        if m:
            keys.setdefault(m.group(1), (i + 2, line, m.group(2).strip()))
    return keys


def s3(h):
    out = []
    for rel in h.md_files():
        is_skill, is_agent = SKILL.search(rel), AGENT.search(rel)
        if not (is_skill or is_agent or COMMAND.search(rel)):
            continue
        md = h.markdown[rel]
        if md.frontmatter is not None and not md.frontmatter_closed:
            out.append(finding("S3", "error", "Frontmatter is not closed", [(rel, 1, "---")],
                               "The file opens frontmatter with --- but never closes it.",
                               "Add the closing --- line after the frontmatter."))
            continue
        keys = _frontmatter_keys(md)
        if is_agent:
            for key in ("name", "description"):
                if key not in keys:
                    out.append(finding("S3", "error", "Agent frontmatter misses a required key",
                                       [(rel, 1, "%s:" % key)],
                                       "Subagent files need %s: in their frontmatter." % key,
                                       "Add %s: to the frontmatter." % key))
        if is_skill and "name" in keys:
            lineno, line, value = keys["name"]
            if value and value[0] not in "\"'|>" and BAD_NAME.search(value):
                out.append(finding("S3", "error", "Skill name has characters Claude Code refuses",
                                   [(rel, lineno, line)],
                                   "A skill name may not contain <, > or control characters.",
                                   "Rename the skill without those characters."))
    return out


def s4(h):
    out = []
    for rel in sorted(h.import_files):
        for lineno, written, _, full in h.import_targets(rel):
            if not os.path.exists(full):
                out.append(finding("S4", "error", "@import points to a missing file",
                                   [(rel, lineno, written)],
                                   "Nothing exists at the imported path, so Claude Code loads "
                                   "nothing.", "Point the import at the file, or remove it."))
    for rel in h.md_files():
        base = os.path.dirname(h.abs(rel))
        for lineno, text in h.markdown[rel].prose:
            for m in LINK.finditer(text):
                target = m.group(1)
                if SCHEME.match(target) or target.startswith(("#", "/")):
                    continue
                path = unquote(target.split("#")[0].split("?")[0])
                if path and not os.path.exists(os.path.join(base, path)):
                    out.append(finding("S4", "error", "Link points to a missing file",
                                       [(rel, lineno, m.group(0))],
                                       "Nothing exists at the linked path.",
                                       "Point the link at the file, or remove it."))
    return out


def _command_names(path):
    return {path.split("/")[-1], path.replace("/", ":")}


def _user_names(config_dir):
    names = set()
    skills = os.path.join(config_dir, "skills")
    if os.path.isdir(skills):
        names.update(os.listdir(skills))
    top = os.path.join(config_dir, "commands")
    for dirpath, _, files in os.walk(top):
        for f in files:
            if f.endswith(".md"):
                rel = os.path.relpath(os.path.join(dirpath, f[:-3]), top)
                names |= _command_names(rel.replace(os.sep, "/"))
    return names


def _enabled_plugins(h):
    values = [h.json_value(rel, skip=False) for rel in SETTINGS]
    values.append(load_json(os.path.join(h.config_dir, "settings.json")))
    plugins = set()
    for value in values:
        enabled = value.get("enabledPlugins") if isinstance(value, dict) else None
        if isinstance(enabled, dict):
            plugins.update(k.split("@")[0] for k, v in enabled.items() if v is True)
    return plugins


def s5(h):
    names = set(BUILTIN_COMMANDS) | _user_names(h.config_dir)
    for rel in h.files:
        m = SKILL.search(rel)
        if m:
            names.add(m.group(1))
            name = _frontmatter_keys(h.markdown[rel]).get("name") if rel in h.markdown else None
            if name and name[2]:
                names.add(name[2].strip("\"'"))
        m = COMMAND.search(rel)
        if m:
            names |= _command_names(m.group(1))
    plugins = _enabled_plugins(h)
    out = []
    for rel in h.md_files():
        for lineno, content in h.markdown[rel].spans:
            token = content.split()[0]
            m = COMMAND_REF.match(token)
            if not m or m.group(1) in ROOT_DIRS:
                continue
            if token[1:] in names or (m.group(2) and m.group(1) in plugins):
                continue
            out.append(finding("S5", "info", "Command or skill reference does not resolve",
                               [(rel, lineno, token)],
                               "No project or user skill, command, built-in command or enabled "
                               "plugin provides %s." % token,
                               "Check the name; it may come from a plugin or layer outside the "
                               "project, or it may have been renamed."))
    return out
