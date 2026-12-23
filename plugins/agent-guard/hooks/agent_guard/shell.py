"""Split a shell command string into the token lists (segments) that actually run.

This is the groundwork for matching rules against unquoted tokens instead of the raw string.
"""
import os
import re
import shlex

from .decision import Decision

SEPARATORS = {";", "&&", "||", "|", "&", "(", ")"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "fish"}
# Control-flow keywords. The body commands of if / for / while follow them.
KEYWORDS = {"if", "then", "else", "elif", "while", "until", "do", "{", "!"}
WRAPPERS = {"command", "exec", "nohup", "time", "nice", "builtin", "stdbuf", "caffeinate", "setsid", "ionice",
            "unbuffer", "chronic"}
# Wrapper options that take a value (so the 10 in `nice -n 10 cmd` is not taken for the command name).
WRAPPER_OPTS_WITH_ARG = {
    "nice": {"-n", "--adjustment"},
    "exec": {"-a"},
    "time": {"-f", "--format", "-o", "--output"},
    "stdbuf": {"-i", "-o", "-e"},
    "caffeinate": {"-t", "-w"},
    "ionice": {"-c", "-n", "-p"},
}
# Tools that inject environment variables or secrets and then run a command:
# (command, subcommand) -> number of arguments after the subcommand.
# The command is whatever follows `--`. Without `--`, it is what is left after options and that many arguments.
ENV_RUNNERS = {
    ("direnv", "exec"): 1, ("op", "run"): 0, ("doppler", "run"): 0, ("aws-vault", "exec"): 1,
    ("mise", "exec"): 0, ("mise", "x"): 0, ("asdf", "exec"): 0, ("dotenvx", "run"): 0,
    ("infisical", "run"): 0, ("dotenv", None): 0, ("with-env", None): 0,
}
ENV_RUNNER_OPTS_WITH_ARG = {"-e", "-f", "-c", "-v", "--env", "--env-file", "--config", "--profile", "--project"}
# Environment variables whose value is run as a command. The engine checks the value itself as a command.
COMMAND_ENV_VARS = {"GIT_PAGER", "GIT_EDITOR", "GIT_SEQUENCE_EDITOR", "GIT_SSH", "GIT_SSH_COMMAND",
                    "GIT_EXTERNAL_DIFF", "GIT_ASKPASS", "GIT_PROXY_COMMAND", "PAGER", "EDITOR", "VISUAL",
                    "SSH_ASKPASS"}
# git environment variables that change where a push goes or which repository is used (these ask).
GIT_ENV_SENSITIVE = re.compile(r"^GIT_(DIR|WORK_TREE|NAMESPACE|EXEC_PATH|COMMON_DIR|INDEX_FILE|CONFIG\w*)=")
PRIVILEGE = {"sudo", "doas"}
SUDO_OPTS_WITH_ARG = {"-u", "-g", "-h", "-p", "-C", "-U", "-r", "-t", "-D", "-R", "-T"}
TIMEOUT_OPTS_WITH_ARG = {"-s", "--signal", "-k", "--kill-after"}
DIR_CHANGERS = {"pushd", "popd"}
ENV_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")

# Start of a heredoc (<<EOF, <<-EOF, <<'EOF', <<"EOF"). The caller excludes <<< (here-strings).
HEREDOC = re.compile(r"<<(-?)[ \t]*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")
# Redirection operators, excluding process substitution (<(...), >(...)).
REDIRECT = re.compile(r"(?:&>>?|>>|>\||>&|<>|<&|>|<)(?!\()")
WORD_BREAK = " \t\n;&|()<>"


def split_segments(command):
    """Split a command at ; && || | & ( ) and yield each segment as a list of unquoted tokens.

    Pass a string that went through preprocess(). Raises ValueError when the string cannot be
    parsed as shell, for example when a quote is not closed.
    """
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()")
    lexer.whitespace_split = True
    # preprocess() removes comments with quoting in mind; don't use shlex's default of dropping text after #.
    lexer.commenters = ""
    segment = []
    for tok in lexer:
        if tok in SEPARATORS or set(tok) <= set(";&|()"):
            if segment:
                yield segment
            segment = []
        else:
            segment.append(tok)
    if segment:
        yield segment


def _runs_shell(text):
    """Whether text (one command) starts a shell once its wrappers are removed."""
    words = text.split()
    try:
        words, _ = strip_prefix(words)
    except Decision:
        return True
    return bool(words) and os.path.basename(words[0]) in SHELLS


def _feeds_shell(before, after):
    """Whether a heredoc body is passed to a shell as commands (bash <<EOF, cat <<EOF | sudo sh, ...)."""
    if _runs_shell(re.split(r"[;&|(]", before)[-1]):
        return True
    # If any stage of the same pipeline is a shell, the body reaches it (cat <<EOF | tee x | sh).
    pipeline = re.split(r";|&&|\|\||&", after)[0]
    return any(_runs_shell(stage) for stage in re.split(r"\|", pipeline)[1:])


def _skip_word(command, i):
    """Return the end position of the word (quotes included) that starts at i."""
    n = len(command)
    quote = None
    while i < n:
        c = command[i]
        if quote:
            if c == "\\" and quote == '"' and i + 1 < n:
                i += 2
                continue
            if c == quote:
                quote = None
        elif c in "'\"":
            quote = c
        elif c == "\\" and i + 1 < n:
            i += 2
            continue
        elif c in WORD_BREAK:
            break
        i += 1
    return i


def preprocess(command, keep_heredoc_operators=True, expanded=None, redirections=None):
    """Read the command one character at a time, tracking quotes, and turn it into one line that is easy to check.

    - Remove comments (from a # at the start of a word to the end of the line)
    - Join line continuations (backslash + newline)
    - Turn newlines outside quotes into command separators (;). Newlines inside quotes are kept
    - Remove redirections (> file, 2>&1, < file, ...) together with their targets
    - Remove heredoc bodies. A body is usually data (a commit message, for example).
      Only bodies passed to a shell (bash <<EOF, cat <<EOF | sh) are returned, to be checked separately.
      The operator itself (<<'EOF') stays in the line unless keep_heredoc_operators is False
    - When expanded is a list, append to it the removed text that the shell still expands: redirection targets
      and the bodies of heredocs whose delimiter is not quoted (<<EOF, but not <<'EOF')
    - When redirections is a list, append to it an (operator, target) pair for each redirection, heredoc and
      here-string, except those that only duplicate a file descriptor (2>&1). A here-string's target is "".
      A heredoc whose delimiter HEREDOC does not match also appends ("<<", ""); its body stays in the line

    Returns: (the cleaned command string, the list of heredoc bodies that are passed to a shell)
    """
    n = len(command)
    lines = []          # cleaned logical lines
    line = []           # the current logical line
    pending = []        # heredocs started on this line: (position in line, end of operator, delimiter, strip tabs)
    shell_bodies = []
    quote = None
    arithmetic = 0      # nesting depth of ((...)) / $((...)). Inside, << < > are operators, not redirections
    i = 0

    # The last character and length of the current line are tracked so that checking them stays O(1).
    # Rebuilding the line for every check made long commands quadratic and could run past the hook timeout.
    last = ""
    length = 0

    def emit(text):
        nonlocal last, length
        line.append(text)
        if text:
            last = text[-1]
            length += len(text)

    def at_word_start():
        return not last or last in WORD_BREAK

    while i < n:
        c = command[i]
        if quote == "'":
            emit(c)
            if c == "'":
                quote = None
            i += 1
            continue
        if c == "\\":
            if i + 1 < n and command[i + 1] == "\n":
                i += 2
                continue
            emit(command[i:i + 2])
            i += 2
            continue
        if quote == '"':
            emit(c)
            if c == '"':
                quote = None
            i += 1
            continue
        # From here on we are outside quotes.
        if c in "'\"":
            quote = c
            emit(c)
            i += 1
            continue
        if command.startswith("((", i):
            arithmetic += 1
            emit("((")
            i += 2
            continue
        if arithmetic and command.startswith("))", i):
            arithmetic -= 1
            emit("))")
            i += 2
            continue
        if arithmetic and c != "\n":
            emit(c)
            i += 1
            continue
        if c == "#" and at_word_start():
            while i < n and command[i] != "\n":
                i += 1
            continue
        if c == "\n":
            text = "".join(line)
            for pos, end, delimiter, strip_tabs, expands in pending:
                body = []
                j = i + 1
                while j <= n:
                    k = command.find("\n", j)
                    k = n if k < 0 else k
                    current = command[j:k]
                    j = k + 1
                    if (current.lstrip("\t") if strip_tabs else current) == delimiter:
                        break
                    body.append(current)
                i = j - 1
                if expanded is not None and expands:
                    expanded.append("\n".join(body))
                if _feeds_shell(text[:pos], text[end:]):
                    shell_bodies.append("\n".join(body))
            pending = []
            lines.append(text)
            line = []
            last = ""
            length = 0
            i += 1
            continue
        if command.startswith("<<<", i):
            emit("<<<")
            if redirections is not None:
                redirections.append(("<<<", ""))
            i += 3
            continue
        if command.startswith("<<", i):
            m = HEREDOC.match(command, i)
            if m:
                pos = length
                operator = m.group(0) if keep_heredoc_operators else " "
                emit(operator)
                pending.append((pos, pos + len(operator), m.group(3), m.group(1) == "-", not m.group(2)))
                if redirections is not None:
                    redirections.append(("<<", m.group(3)))
                i = m.end()
                continue
            if redirections is not None:
                redirections.append(("<<", ""))
        # Redirections. A numbered one such as 2>&1 counts only when the digits start a word.
        j = i
        if c.isdigit() and at_word_start():
            while j < n and command[j].isdigit():
                j += 1
        m = REDIRECT.match(command, j)
        if m:
            i = m.end()
            while i < n and command[i] in " \t":
                i += 1
            start = i
            if m.group(0) in (">&", "<&") and i < n and (command[i].isdigit() or command[i] == "-"):
                while i < n and (command[i].isdigit() or command[i] == "-"):
                    i += 1
            else:
                i = _skip_word(command, i)
                if expanded is not None:
                    expanded.append(command[start:i])
            operator, target = m.group(0), command[start:i]
            if redirections is not None and not (operator in (">&", "<&") and target.isdigit()):
                redirections.append((operator, target))
            emit(" ")
            continue
        emit(c)
        i += 1
    # A heredoc whose input ends on its own line has no body, so there is nothing to remove.
    lines.append("".join(line))
    return " ; ".join(lines), shell_bodies


def strip_prefix(seg):
    """Remove environment assignments and wrapper commands so the command that actually runs comes first.

    Returns: (the remaining tokens, whether sudo / doas was in front)
    Raises Decision for prefixes that cannot be judged (overriding GIT_* variables, unknown env options).
    """
    privileged = False
    while seg:
        tok = seg[0]
        head = os.path.basename(tok)
        if tok in KEYWORDS:
            seg = seg[1:]
        elif ENV_ASSIGNMENT.match(tok):
            if GIT_ENV_SENSITIVE.match(tok):
                raise Decision("ask", f"a git environment variable is overridden: {tok.split('=', 1)[0]}")
            seg = seg[1:]
        elif head == "env":
            seg = seg[1:]
            while seg and seg[0].startswith("-"):
                if seg[0] not in ("-i", "--ignore-environment", "-0", "--null"):
                    raise Decision("ask", f"cannot judge a command run with the env option {seg[0]}")
                seg = seg[1:]
        elif head in PRIVILEGE:
            privileged = True
            seg = _skip_options(seg[1:], SUDO_OPTS_WITH_ARG)
        elif head == "timeout":
            seg = _skip_options(seg[1:], TIMEOUT_OPTS_WITH_ARG)
            seg = seg[1:]  # the duration
        elif head in WRAPPERS:
            seg = _skip_options(seg[1:], WRAPPER_OPTS_WITH_ARG.get(head, set()))
        elif (head, seg[1] if len(seg) > 1 else None) in ENV_RUNNERS or (head, None) in ENV_RUNNERS:
            sub = seg[1] if len(seg) > 1 and (head, seg[1]) in ENV_RUNNERS else None
            rest = seg[2:] if sub else seg[1:]
            if "--" in rest:
                seg = rest[rest.index("--") + 1:]
            else:
                rest = _skip_options(rest, ENV_RUNNER_OPTS_WITH_ARG)
                seg = rest[ENV_RUNNERS[(head, sub)]:]
        else:
            break
    return seg, privileged


def _skip_options(seg, opts_with_arg):
    while seg and seg[0].startswith("-"):
        opt = seg[0]
        if opt == "--":
            return seg[1:]
        seg = seg[2:] if opt in opts_with_arg else seg[1:]
    return seg


def substitution_text(token):
    """Turn a token that contains command substitution ($(...), `...`) into a string whose contents can be checked."""
    return token.replace("$(", " ; ").replace("`", " ; ").replace(")", " ; ")
