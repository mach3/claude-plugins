"""Deny calls that stay inside Claude Code's sandbox although they run a command the user excluded from it.

Claude Code takes a Bash call out of the sandbox only when sandbox.excludedCommands covers every command in it and
the call has none of some shapes. A call such as `gh pr list | jq .` therefore runs inside the sandbox and fails with
errors that look like bugs in the code.

Policy: it is not a security boundary, so a command that cannot be read is let through, and a settings file that
cannot be read is ignored.
The shapes were measured on Claude Code 2.1.357; the README lists them.
"""
import json
import os
import re
from typing import NamedTuple

from . import git_push
from .decision import Decision
from .shell import DIR_CHANGERS, ENV_ASSIGNMENT, HEREDOC, KEYWORDS, WORD_BREAK, preprocess, split_segments

# An argument that split_segments takes for a separator: "", '|', \;
OPERATOR_ARGUMENT = re.compile(r"""(["'])[;&|()]*\1|\\[;&|()]""")
PLACEHOLDER = "_"
PARAMETER_EXPANSION = re.compile(r"\$\{[^{}()\s'\"`$\\]*\}")
TEST_OPENER = re.compile(r"\[\[\s")
TEST_EXPRESSION = re.compile(r"\[\[\s.*?\s\]\]", re.DOTALL)
FUNCTION_PARENTHESES = re.compile(r"\(\s*\)")
CASE_WORD = re.compile(r"\bcase\s")
DURATION = re.compile(r"^[0-9.]+[smhd]?$")
# Wrappers that Claude Code looks through when they have no options of their own
PLAIN_WRAPPERS = {"nohup", "time", "nice"}
BLOCK_OPENERS = {"if", "while", "until", "{"}
COMMANDLESS_WORDS = {"for", "select", "done", "fi", "}"}

INTRO = ("this call would run inside the sandbox although {names} is excluded from it, because of how the call is "
         "written. It would fail with errors that are not bugs in the code (x509: OSStatus -26276, listen EPERM, ...). "
         "Rewrite it:")
OUTRO = ("If no rewrite does the job, give the user the command to run themselves. "
         "Do not retry with dangerouslyDisableSandbox. (sandbox.excluded-command)")
ANY_COMMAND = ""
FIXES = {
    "redirection": {
        ANY_COMMAND: "drop the redirection or heredoc (2>&1 is fine) and read the output from the tool result",
        "gh": "to save an API response, use curl -o <file> -H \"Authorization: Bearer $(gh auth token)\" "
              "https://api.github.com/...; to pass a body, write it with the Write tool and use --body-file <path>",
        "playwright-cli": "screenshot, pdf, snapshot and eval save their output with --filename=<path>",
    },
    "other command": {
        ANY_COMMAND: "run {names} in a Bash call of its own, without the commands that are not excluded",
        "gh": "filter with --jq or --template instead of a pipe",
    },
    "substitution": {
        ANY_COMMAND: "remove every backtick, $(, <( and $'...' from the call; quoting or escaping them does not help. "
                     "Put the text in a file with the Write tool and pass the file, or write the value out literally",
        "gh": "pass a body with --body-file <path>",
    },
    "grouping": {ANY_COMMAND: "use one Bash call per command instead of a subshell, a loop or a condition"},
    "cd": {
        ANY_COMMAND: "do not change the directory in the same call",
        "gh": "name the repository with -R OWNER/REPO",
    },
    "prefix": {ANY_COMMAND: "call {names} by its bare name, without its path or `command`"},
}


class Settings(NamedTuple):
    enabled: bool
    excluded: tuple
    allow_unsandboxed: bool


def check(command, cwd, config, disable_sandbox):
    """Return a deny Decision when the call has to be rewritten to leave the sandbox, otherwise None."""
    if not config.sandbox_commands or "sandbox" in config.disabled:
        return None
    if not any(name in command for name in config.sandbox_commands):
        return None
    redirections = []
    text = PARAMETER_EXPANSION.sub(PLACEHOLDER, command)
    text, _ = preprocess(text, keep_heredoc_operators=False, redirections=redirections)
    if ("<<", "") in redirections:
        return None
    try:
        text, shape_causes = _mask_substitutions_and_operators(text)
        segments = list(split_segments(text))
    except (ValueError, RecursionError):
        return None
    if any(_strip_prefix(seg)[:1] in (["case"], ["function"]) for seg in segments):
        return None
    if not any(_listed(_strip_prefix(seg), config.sandbox_commands) for seg in segments):
        return None

    settings = load_settings(os.environ.get("CLAUDE_PROJECT_DIR") or cwd)
    if not settings.enabled or (disable_sandbox and settings.allow_unsandboxed):
        return None

    names, causes = _judge_segments(segments, config.sandbox_commands, settings.excluded)
    if not names:
        return None
    if redirections:
        causes.add("redirection")
    if "`" in command or "$(" in command:
        causes.add("substitution")
    causes |= shape_causes
    return Decision("deny", _reason(names, causes)) if causes else None


def _judge_segments(segments, listed, excluded):
    names, causes = set(), set()
    for seg in segments:
        if seg[0] in BLOCK_OPENERS or seg[0] in COMMANDLESS_WORDS:
            causes.add("grouping")
        if seg[0] in COMMANDLESS_WORDS:
            continue
        rest = _strip_prefix(seg)
        if not rest:
            if not all(tok in KEYWORDS for tok in seg):
                causes.add("other command")
            continue
        bare = _listed(rest, listed)
        # An entry can name a path, but `command *` takes nothing out of the sandbox
        covered_as_written = rest[0] != "command" and _covered(rest, excluded)
        if bare and (covered_as_written or _covered(bare, excluded)):
            names.add(bare[0])
            if bare != rest and not covered_as_written:
                causes.add("prefix")
        elif rest[0] == "cd" or rest[0] in DIR_CHANGERS:
            causes.add("cd")
        elif not covered_as_written:
            causes.add("other command")
    return names, causes


def _reason(names, causes):
    names = sorted(names)
    fixes = []
    for cause, by_command in FIXES.items():
        if cause in causes:
            parts = [by_command[ANY_COMMAND]] + [by_command[name] for name in names if name in by_command]
            fixes.append(f"- {cause}: " + "; ".join(parts))
    lines = "\n".join([INTRO, *fixes, OUTRO])
    return lines.replace("{names}", " and ".join(names))


def _strip_prefix(seg):
    """Unlike shell.strip_prefix, stop at anything whose effect on the sandbox is not known (sudo, env -u, ...)."""
    while seg:
        following = seg[1] if len(seg) > 1 else ""
        if seg[0] in KEYWORDS or ENV_ASSIGNMENT.match(seg[0]):
            seg = seg[1:]
        elif seg[0] == "env" and ENV_ASSIGNMENT.match(following):
            seg = seg[1:]
        elif seg[0] in PLAIN_WRAPPERS and following and not following.startswith("-"):
            seg = seg[1:]
        elif seg[0] == "timeout" and DURATION.match(following):
            seg = seg[2:]
        else:
            break
    return seg


def _listed(words, listed):
    if len(words) > 1 and words[0] == "command" and not words[1].startswith("-"):
        words = words[1:]
    if not words:
        return None
    bare = [os.path.basename(words[0]), *words[1:]]
    # gh auth token works inside the sandbox, and running it alone would print the token
    if bare[0] not in listed or bare[:3] == ["gh", "auth", "token"]:
        return None
    return bare


def _covered(words, excluded):
    text = " ".join(words)
    return any(_entry_pattern(entry).fullmatch(text) for entry in excluded)


def _entry_pattern(entry):
    entry = entry.strip()
    tail = ""
    if entry.endswith((" *", ":*")):
        entry, tail = entry[:-2], "( .*)?"
    return re.compile(".*".join(map(re.escape, entry.split("*"))) + tail, re.DOTALL)


def _mask_substitutions_and_operators(text):
    out = []
    causes = set()
    in_double = False
    i = 0
    while i < len(text):
        c = text[i]
        end = i + 1
        argument = None if in_double else OPERATOR_ARGUMENT.match(text, i)
        test = None
        if not in_double and text[i - 1:i] in WORD_BREAK and TEST_OPENER.match(text, i):
            test = TEST_EXPRESSION.match(text, i)
            if not test:
                raise ValueError("a [[ without its ]]")
        replace = bool(argument or test)
        if replace:
            end = (argument or test).end()
        elif c == "\\":
            end = i + 2
        elif c == "`" or text.startswith("$(", i) or (not in_double and text.startswith(("<(", ">("), i)):
            causes.add("substitution")
            end = _skip_backticks(text, i + 1) if c == "`" else _skip_substitution(text, i + 2)
            replace = True
            if end is None:
                out.append(PLACEHOLDER + ('"' if in_double else ""))
                break
        elif c == '"':
            in_double = not in_double
        elif c == "'" and not in_double:
            close = text.find("'", i + 1)
            end = len(text) if close < 0 else close + 1
        elif c == "(" and not in_double:
            if text[i - 1:i] not in WORD_BREAK or FUNCTION_PARENTHESES.match(text, i):
                raise ValueError("an array, a glob or a function definition")
            causes.add("grouping")
        elif not in_double and text.startswith(("$'", '$"'), i):
            causes.add("substitution")
        out.append(PLACEHOLDER if replace else text[i:end])
        i = end
    return "".join(out), causes


def _skip_backticks(text, i):
    while i < len(text):
        if text[i] == "`":
            return i + 1
        i += 2 if text[i] == "\\" else 1
    return None


def _skip_double_quotes(text, i):
    while i is not None and i < len(text):
        if text[i] == '"':
            return i + 1
        if text.startswith("$(", i):
            i = _skip_substitution(text, i + 2)
        else:
            i += 2 if text[i] == "\\" else 1
    return None


def _skip_substitution(text, i):
    depth = 1
    delimiters = []
    while i is not None and i < len(text):
        c = text[i]
        heredoc = HEREDOC.match(text, i)
        if text.startswith("<<<", i):
            i += 3
        elif text.startswith("<<", i) and (not heredoc or text[heredoc.end():heredoc.end() + 1] not in WORD_BREAK):
            return None
        elif CASE_WORD.match(text, i):
            return None
        elif heredoc:
            delimiters.append((heredoc.group(3), heredoc.group(1) == "-"))
            i = heredoc.end()
        elif c == "\n" and delimiters:
            i = _skip_heredoc_bodies(text, i + 1, delimiters)
            delimiters = []
        elif c == "'":
            close = text.find("'", i + 1)
            i = None if close < 0 else close + 1
        elif c == '"':
            i = _skip_double_quotes(text, i + 1)
        elif c == "\\":
            i += 2
        else:
            depth += {"(": 1, ")": -1}.get(c, 0)
            i += 1
            if depth == 0:
                return i
    return None


def _skip_heredoc_bodies(text, i, delimiters):
    for delimiter, strips_tabs in delimiters:
        closing = re.compile(("^\t*" if strips_tabs else "^") + delimiter + "$", re.MULTILINE).search(text, i)
        if closing:
            i = closing.end()
    return i


def load_settings(project_dir):
    """Read what the settings files say about the sandbox. A value that cannot be read counts as not set.

    Managed settings and --settings are not read.
    """
    main_checkout = _main_checkout(project_dir)
    user = _read_sandbox(os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"),
                                      "settings.json"))
    # In a worktree, Claude Code uses the local file of the main checkout. It also reads one that a version before
    # 2.1.211 left in the starting directory; the main checkout's wins for a single value.
    files = [_read_sandbox(os.path.join(root, ".claude", name)) for root, name in (
        (main_checkout, "settings.local.json"),
        (project_dir, "settings.local.json"),
        (project_dir, "settings.json"),
    ) if root] + [user]
    excluded = []
    for values in files:
        entries = values.get("excludedCommands")
        if isinstance(entries, list):
            excluded += [entry for entry in entries if isinstance(entry, str)]
    return Settings(
        enabled=_first_boolean(files, "enabled", False),
        excluded=tuple(excluded),
        allow_unsandboxed=user.get("allowUnsandboxedCommands") is not False
        and _first_boolean(files, "allowUnsandboxedCommands", True),
    )


def _first_boolean(files, key, default):
    return next((values[key] for values in files if isinstance(values.get(key), bool)), default)


def _read_sandbox(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, RecursionError):
        return {}
    values = data.get("sandbox") if isinstance(data, dict) else None
    return values if isinstance(values, dict) else {}


def _main_checkout(project_dir):
    try:
        answer = git_push.git(["rev-parse", "--show-toplevel", "--git-dir", "--git-common-dir"], project_dir)
    except (Decision, ValueError):
        return None
    paths = (answer or "").split("\n")
    if len(paths) != 3:
        return None
    toplevel, git_dir, common_dir = (os.path.realpath(os.path.join(project_dir, path)) for path in paths)
    if git_dir != common_dir and os.path.basename(common_dir) == ".git":
        return os.path.dirname(common_dir)
    return toplevel
