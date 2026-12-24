"""P1, P2, P5–P7: permission rules, tracked local settings, personal paths and hooks."""
import os
import re
import shlex

from .harness import SETTINGS, Skip, finding, git, inside, join_path, json_quote

SHARED = (".claude/settings.json", ".mcp.json")
LISTS = ("allow", "ask", "deny")
RULE = re.compile(r"^([A-Za-z0-9_]+)(?:\((.*)\))?$", re.S)
BROAD_COMMANDS = frozenset("sh bash zsh python python3 node deno bun ruby perl npx pnpx bunx "
                           "curl wget eval env xargs sudo".split())
INTERPRETERS = frozenset("python python3 node bash sh zsh ruby perl deno bun".split())
INLINE_FLAGS = ("-c", "-e", "-m")
PERSONAL_PATH = re.compile(r"/Users/[^/\s]+/|/home/[^/\s]+/|[A-Za-z]:\\Users\\[^\\\s]+\\")
EXACT_MATCHER = re.compile(r"^[A-Za-z0-9_ ,|-]*$")
SHELL_OPERATORS = re.compile(r"[;&|<>`()\n]")
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


class Rule:
    def __init__(self, text):
        self.text = text
        m = RULE.match(text)
        self.tool = m.group(1) if m else None
        spec = m.group(2) if m else None
        self.everything = spec is None or spec in ("*", ":*")
        self.prefix = self.word = None
        if not self.everything:
            if spec.endswith(":*") or spec.endswith(" *"):
                self.prefix, self.word = spec[:-2].rstrip(), True
            elif spec.endswith("*"):
                self.prefix, self.word = spec[:-1], False
        self.exact = None if self.everything or self.prefix is not None else spec

    def _matches(self, command):
        if self.word:
            return command == self.prefix or command.startswith(self.prefix + " ")
        return command.startswith(self.prefix)

    def covers(self, other):
        if self.tool is None or self.tool != other.tool or self.text == other.text:
            return False
        if self.everything:
            return True
        if self.tool != "Bash" or other.everything or self.exact is not None:
            return False
        if self.word and other.word is False and other.prefix == self.prefix:
            return False
        return self._matches(other.prefix if other.prefix is not None else other.exact)

    def broad(self):
        if self.tool == "WebFetch":
            return self.everything and "(" not in self.text
        if self.tool != "Bash":
            return False
        return self.everything or (self.prefix is not None
                                   and self.prefix.strip() in BROAD_COMMANDS)


def _permission_entries(h):
    entries = []
    for rel in SETTINGS:
        permissions = h.json_get(rel, "permissions", dict)
        for name in LISTS if permissions else ():
            rules = permissions.get(name)
            if isinstance(rules, list):
                entries += [(rel, name, r) for r in rules if isinstance(r, str)]
    return entries


def _loc(rel, name, rule):
    return (rel, None, json_quote("permissions." + name, rule))


def p1(h):
    out = []
    for rel, name, rule in _permission_entries(h):
        if name == "allow" and Rule(rule).broad():
            out.append(finding("P1", "warning", "Allow rule is overly broad", [_loc(rel, name, rule)],
                               "The rule allows any command or interpreter invocation without "
                               "asking.", "Narrow it to the commands the project needs."))
    permissions = h.json_get(".claude/settings.json", "permissions", dict)
    if permissions and permissions.get("defaultMode") == "bypassPermissions":
        out.append(finding("P1", "warning", "Shared settings bypass every permission check",
                           [(".claude/settings.json", None,
                             json_quote("permissions.defaultMode", "bypassPermissions"))],
                           "Everyone who opens the project skips every permission prompt.",
                           "Remove it from shared settings; set it locally if needed."))
    return out


def p2(h):
    entries = _permission_entries(h)
    out = []
    seen = set()
    for entry in entries:
        if entry in seen:
            out.append(finding("P2", "warning", "Permission rule is duplicated", [_loc(*entry)],
                               "The same rule appears twice in permissions.%s." % entry[1],
                               "Keep one of them."))
        seen.add(entry)
    allows = [(e, Rule(e[2])) for e in entries if e[1] == "allow"]
    for narrow, narrow_rule in allows:
        broad, broad_rule = next(((b, rule) for b, rule in allows
                                  if b[0] == narrow[0] and rule.covers(narrow_rule)),
                                 (None, None))
        if broad is None:
            continue
        if narrow_rule.covers(broad_rule):
            title, evidence, detail = ("Permission rule is duplicated",
                                       "Both rules allow the same commands.",
                                       "Keep one of them.")
        else:
            title, evidence, detail = ("Allow rule is covered by a broader one",
                                       "Every command the narrower rule allows is already "
                                       "allowed.",
                                       "Remove the narrower rule.")
        out.append(finding("P2", "warning", title, [_loc(*narrow), _loc(*broad)], evidence,
                           detail))
    restricted = {}
    for entry in entries:
        if entry[1] != "allow":
            restricted.setdefault(entry[2], []).append(entry)
    for allow, _ in allows:
        for other in restricted.get(allow[2], []):
            out.append(finding("P2", "warning", "Rule is both allowed and restricted",
                               [_loc(*allow), _loc(*other)],
                               "The same rule is in permissions.allow and permissions.%s; only "
                               "one of them can take effect." % other[1],
                               "Keep the one that states the intent."))
    return out


def p5(h):
    if not h.in_git:
        raise Skip("not a git repository")
    result = git(h.root, "ls-files", "--error-unmatch", "--", ".claude/settings.local.json")
    if result is None:
        raise Skip("git could not be run")
    if result.returncode != 0:
        return []
    return [finding("P5", "error", "Personal settings file is tracked by git",
                    [(".claude/settings.local.json", None, "")],
                    ".claude/settings.local.json is in the index, so one person's settings are "
                    "shared with everyone.",
                    "Untrack it with git rm --cached and add it to .gitignore.")]


def _strings(value, path):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(item, join_path(path, key))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from _strings(item, join_path(path, i))


def p6(h):
    out = []
    for rel in SHARED:
        for path, text in _strings(h.json_value(rel), ""):
            if PERSONAL_PATH.search(text):
                out.append(finding("P6", "warning", "Shared settings hold a personal absolute path",
                                   [(rel, None, path)],
                                   "The path exists only on one person's machine.",
                                   "Use $CLAUDE_PROJECT_DIR or a relative path, or move the "
                                   "entry to a local settings file."))
    return out


def hook_script(command, args, root):
    def expand(text):
        return text.replace("${CLAUDE_PROJECT_DIR}", root).replace("$CLAUDE_PROJECT_DIR", root)

    if args is not None:
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            return None
        argv = [expand(command)] + [expand(a) for a in args]
    else:
        text = expand(command)
        if SHELL_OPERATORS.search(text):
            return None
        try:
            argv = shlex.split(text)
        except ValueError:
            return None
    if not argv or any("$" in a or a.startswith("~") for a in argv) or ASSIGNMENT.match(argv[0]):
        return None
    first = argv[0]
    if os.path.basename(first) in INTERPRETERS:
        if len(argv) < 2 or argv[1] in INLINE_FLAGS or argv[1].startswith("-"):
            return None
        first = argv[1]
    if "/" not in first:
        return None
    path = os.path.normpath(first if os.path.isabs(first) else os.path.join(root, first))
    return path if inside(path, root) and path != root else None


def _hook_groups(h):
    for rel in SETTINGS:
        hooks = h.json_get(rel, "hooks", dict)
        for event, groups in (hooks or {}).items():
            for group in groups if isinstance(groups, list) else []:
                if isinstance(group, dict):
                    yield rel, event, group


def p7(h):
    out = []
    for rel, event, group in _hook_groups(h):
        matcher = group.get("matcher")
        if isinstance(matcher, str) and matcher not in ("", "*") \
                and not EXACT_MATCHER.match(matcher):
            try:
                re.compile(matcher)
            except re.error as e:
                out.append(finding("P7", "warning", "Hook matcher is not a valid regular expression",
                                   [(rel, None, json_quote("hooks.%s.matcher" % event, matcher))],
                                   "Python cannot compile it (%s); Claude Code reads it as a "
                                   "JavaScript regular expression, so check it there." % e.msg,
                                   "Fix the pattern, or list the tool names with |."))
        hooks = group.get("hooks")
        for hook in hooks if isinstance(hooks, list) else []:
            if not isinstance(hook, dict) or hook.get("type") != "command" \
                    or not isinstance(hook.get("command"), str):
                continue
            command, args = hook["command"], hook.get("args")
            script = hook_script(command, args, h.root)
            if script is None or os.path.exists(script):
                continue
            written = command if not isinstance(args, list) else " ".join([command] + args)
            out.append(finding("P7", "error", "Hook runs a script that does not exist",
                               [(rel, None, json_quote("hooks." + event, written))],
                               "%s does not exist." % h.rel(script),
                               "Point the hook at the script, or remove the hook."))
    return out
