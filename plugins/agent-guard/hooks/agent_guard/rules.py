"""Declarative rules and how they are matched.

Rules match the token list after quotes and wrappers are removed, never the raw string.

Rule fields:
- id:        the rule's identifier. Shown in the decision reason
- category:  the category name. The unit that userConfig's disabled_categories turns off
- decision:  "ask" or "deny"
- command:   a pattern for the command name (basename). A string or an array. Globs are allowed (mkfs*, ...)
- args:      patterns that must appear, in this order, among the positional arguments (tokens not starting
             with -). They need not be adjacent. Each element is a glob; | separates alternatives
- flags:     option conditions. An array of arrays: the inner arrays are "any of", the outer is "all of".
             "-f" matches -f and also short option clusters such as -rf.
             Writing a value pattern after = ("--method=POST|DELETE") matches the value too
- not_flags: options that stop the rule from matching when any of them is present (--local, --dry-run, ...)
- not_args:  patterns that stop the whole rule from matching when any positional argument matches
- predicate: an extra test. "sql" (contains destructive SQL), "mongo" (contains a destructive MongoDB call),
             "graphql_mutation" (contains a GraphQL mutation),
             "graphql_irreversible" (contains a mutation that merges a PR, deletes a repository or branch, ...)
- reason:    the explanation shown on the confirmation prompt or as the deny reason
"""
import os
import re
from fnmatch import fnmatchcase

PREDICATES = {
    "sql": re.compile(
        r"\b(DROP|TRUNCATE)\b"
        r"|\bDELETE\s+FROM\b(?![^;]*\bWHERE\b)"
        r"|\bUPDATE\s+\S+\s+SET\b(?![^;]*\bWHERE\b)",
        re.IGNORECASE,
    ),
    "mongo": re.compile(
        r"\.(dropDatabase|drop)\s*\("
        r"|\.(deleteMany|remove)\s*\(\s*\{\s*\}\s*\)"
    ),
    "graphql_mutation": re.compile(r"\bmutation\b"),
    "graphql_irreversible": re.compile(
        r"\b(mergePullRequest|enablePullRequestAutoMerge|mergeBranch|deleteRepository|archiveRepository"
        r"|transferRepository|deleteRef|updateRef|updateRefs|deleteBranchProtectionRule"
        r"|updateBranchProtectionRule)\b"
    ),
}
SHORT_CLUSTER = re.compile(r"^-[A-Za-z0-9]+$")
ALLOWED_KEYS = {"id", "category", "decision", "command", "args", "flags", "not_flags", "not_args", "predicate",
                "reason"}


class Rule:
    __slots__ = ("id", "category", "decision", "commands", "args", "flags", "not_flags", "not_args", "predicate",
                 "reason")

    def __init__(self, id, category, decision, command, reason, args=(), flags=(), not_flags=(), not_args=(),
                 predicate=None):
        if decision not in ("ask", "deny"):
            raise ValueError(f"{id}: decision must be ask or deny: {decision!r}")
        if predicate is not None and predicate not in PREDICATES:
            raise ValueError(f"{id}: unknown predicate: {predicate!r}")
        self.id = id
        self.category = category
        self.decision = decision
        self.commands = (command,) if isinstance(command, str) else tuple(command)
        self.args = tuple(args)
        self.flags = tuple(tuple(group) for group in flags)
        self.not_flags = tuple(not_flags)
        self.not_args = tuple(not_args)
        self.predicate = predicate
        self.reason = reason

    @classmethod
    def from_dict(cls, data):
        """Turn one entry of an extra rules file (JSON) into a Rule. Raises ValueError when it is invalid."""
        if not isinstance(data, dict):
            raise ValueError("a rule must be an object")
        unknown = set(data) - ALLOWED_KEYS
        if unknown:
            raise ValueError(f"unknown fields: {', '.join(sorted(unknown))}")
        for key in ("id", "decision", "command", "reason"):
            if key not in data:
                raise ValueError(f"missing {key}")
        command = data["command"]
        if not (isinstance(command, str) or (isinstance(command, list) and command
                                             and all(isinstance(c, str) for c in command))):
            raise ValueError(f"{data['id']}: command must be a string or an array of strings")
        flags = data.get("flags", [])
        if not (isinstance(flags, list) and all(isinstance(g, list) and all(isinstance(f, str) for f in g)
                                                for g in flags)):
            raise ValueError(f"{data['id']}: flags must be an array of arrays of strings")
        for key in ("args", "not_flags", "not_args"):
            value = data.get(key, [])
            if not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
                raise ValueError(f"{data['id']}: {key} must be an array of strings")
        return cls(
            id=str(data["id"]), category=str(data.get("category", "custom")), decision=data["decision"],
            command=command, reason=str(data["reason"]), args=data.get("args", []), flags=flags,
            not_flags=data.get("not_flags", []), not_args=data.get("not_args", []), predicate=data.get("predicate"),
        )

    def matches(self, name, args):
        if not any(fnmatchcase(name, c) for c in self.commands):
            return False
        values = positionals(args)
        if self.args and not _subsequence(self.args, values):
            return False
        if any(_glob(v, p) for p in self.not_args for v in values):
            return False
        if not all(any(has_flag(args, f) for f in group) for group in self.flags):
            return False
        if any(has_flag(args, f) for f in self.not_flags):
            return False
        if self.predicate and not PREDICATES[self.predicate].search(" ".join(args)):
            return False
        return True


def command_name(token):
    """The command name without its path and @version. npx wrangler@4 -> wrangler"""
    name = os.path.basename(token)
    if "@" in name[1:]:
        name = name[0] + name[1:].split("@", 1)[0]
    return name


def positionals(args):
    result = []
    for i, a in enumerate(args):
        if a == "--":
            result.extend(args[i + 1:])
            break
        if not a.startswith("-") or a == "-":
            result.append(a)
    return result


def _glob(value, pattern, ignore_case=False):
    if ignore_case:
        value = value.lower()
    return any(fnmatchcase(value, p.lower() if ignore_case else p) for p in pattern.split("|"))


def _subsequence(patterns, values):
    it = iter(values)
    return all(any(_glob(v, p) for v in it) for p in patterns)


def has_flag(args, spec):
    name, _, values = spec.partition("=")
    is_short = len(name) == 2 and name[0] == "-" and name[1] != "-"
    for i, a in enumerate(args):
        if a == "--":
            return False
        if values:
            if a == name and i + 1 < len(args) and _glob(args[i + 1], values, ignore_case=True):
                return True
            if a.startswith(name + "=") and _glob(a[len(name) + 1:], values, ignore_case=True):
                return True
            if is_short and a.startswith(name) and len(a) > 2 and _glob(a[2:], values, ignore_case=True):
                return True
        else:
            if a == name:
                return True
            # A negative value such as --dry-run=false counts as the option being absent
            if name.startswith("--") and a.startswith(name + "=") \
                    and a[len(name) + 1:].lower() not in ("false", "0", "no", "off"):
                return True
            if is_short and SHORT_CLUSTER.match(a) and name[1] in a[1:]:
                return True
    return False
