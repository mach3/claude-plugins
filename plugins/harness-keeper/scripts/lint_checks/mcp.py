"""M1–M3: MCP servers never called in the local transcripts, disabled or stale server names,
and token-like literals in MCP and settings env."""
import datetime
import json
import os
import re

import report

from .harness import LOCAL_FILES, SETTINGS, Skip, finding, git, inside

MIN_SESSIONS = 10
SECRET_FILES = (".mcp.json",) + SETTINGS
MIN_SECRET_CHARS = 8
SERVER_LISTS = ("enabledMcpjsonServers", "disabledMcpjsonServers")
SECRET_WORD = re.compile(r"(?:TOKEN|SECRET|PASSWORD|API[_-]?KEY|ACCESS[_-]?KEY"
                         r"|PRIVATE[_-]?KEY)(?:[_\-0-9]|$)", re.I)
NOT_SECRET = re.compile(r"[_-](?:FILE|PATH|DIR|TTL_MS)$", re.I)
CAMEL = (re.compile(r"([A-Z]+)([A-Z][a-z])"), re.compile(r"([a-z0-9])([A-Z])"))
AUTHORIZATION = re.compile(r"^(?:Proxy-)?Authorization$", re.I)
DEFAULT = re.compile(r"\$\{[^}:]*:-([^}]+)\}")
REFERENCE = re.compile(r"\$\{[^}]*\}|\$[A-Za-z_][A-Za-z0-9_]*")


def _servers(h, skip=True):
    if ".mcp.json" not in h.files and h.exists(".mcp.json"):
        if not skip:
            return {}
        raise Skip(".mcp.json is not in the project layer (it is ignored or not readable)")
    return h.json_get(".mcp.json", "mcpServers", dict, skip) or {}


def _server_lists(h):
    lists = {key: [] for key in SERVER_LISTS}
    for rel in SETTINGS:
        for key in SERVER_LISTS:
            names = h.json_get(rel, key, list) or []
            lists[key] += [(rel, n) for n in names if isinstance(n, str)]
    return lists


def normalize_server(name):
    return re.sub(r"[^A-Za-z0-9_-]", "_", name)


def encode_path(path):
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def _checkouts(h):
    if not h.in_git:
        return [h.root]
    result = git(h.root, "worktree", "list", "--porcelain")
    if result is None or result.returncode != 0:
        return [h.root]
    paths = [line[len(b"worktree "):].decode("utf-8", "surrogateescape")
             for line in result.stdout.splitlines() if line.startswith(b"worktree ")]
    return [os.path.realpath(p) for p in paths] or [h.root]


def _since(h):
    mtime = os.path.getmtime(h.abs(".mcp.json"))
    if not h.in_git:
        return mtime
    status = git(h.root, "status", "--porcelain", "--", ".mcp.json")
    if status is None or status.returncode != 0 or status.stdout.strip():
        return mtime
    result = git(h.root, "log", "-1", "--format=%ct", "--", ".mcp.json")
    if result is not None and result.returncode == 0 and result.stdout.strip():
        return int(result.stdout.strip())
    return mtime


def _time(stamp):
    if not isinstance(stamp, str):
        return None
    try:
        return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _calls(record):
    if record.get("type") != "assistant":
        return []
    content = (record.get("message") or {}).get("content")
    if not isinstance(content, list):
        return []
    return [item["name"] for item in content
            if isinstance(item, dict) and item.get("type") == "tool_use"
            and str(item.get("name", "")).startswith("mcp__")]


def _scan(path, roots=None):
    cwd, first, last_line, calls = None, None, None, []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"timestamp"' in line:
                last_line = line
            wants_cwd = cwd is None and '"cwd"' in line
            if not wants_cwd and not ('"mcp__' in line and '"tool_use"' in line):
                continue
            try:
                record = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(record, dict):
                continue
            if wants_cwd and isinstance(record.get("cwd"), str):
                cwd, first = record["cwd"], _time(record.get("timestamp"))
                if roots is not None and not _inside_any(cwd, roots):
                    return cwd, first, None, []
            calls += _calls(record)
    last = None
    if last_line:
        try:
            last = _time(json.loads(last_line).get("timestamp"))
        except (ValueError, RecursionError, AttributeError):
            pass
    return cwd, first, last or first, calls


def _inside_any(path, roots):
    path = os.path.realpath(path)
    return any(inside(path, r) for r in roots)


def _sessions(h, roots, since):
    projects = os.path.join(h.config_dir, "projects")
    if not os.path.isdir(projects):
        raise Skip("no transcripts under %s" % projects)
    prefixes = [encode_path(r) for r in roots]
    try:
        dirs = sorted(d for d in os.listdir(projects) if any(d.startswith(p) for p in prefixes))
    except OSError as e:
        raise Skip("cannot read %s: %s" % (projects, e))
    sessions = []
    for d in dirs:
        directory = os.path.join(projects, d)
        try:
            names = sorted(n for n in os.listdir(directory) if n.endswith(".jsonl"))
        except OSError as e:
            raise Skip("cannot read %s: %s" % (directory, e))
        for name in names:
            path = os.path.join(directory, name)
            try:
                if os.path.getmtime(path) < since:
                    continue
                cwd, first, last, calls = _scan(path, roots)
                if (cwd is None or not _inside_any(cwd, roots) or last is None
                        or (first or last) < since):
                    continue
                sub = os.path.join(directory, name[:-len(".jsonl")], "subagents")
                try:
                    agents = sorted(os.listdir(sub))
                except (FileNotFoundError, NotADirectoryError):
                    agents = []
                for agent in agents:
                    if agent.endswith(".jsonl"):
                        calls += _scan(os.path.join(sub, agent))[3]
            except OSError as e:
                raise Skip("cannot read a transcript in %s: %s" % (directory, e))
            sessions.append((first or last, last, calls))
    return sessions


def _day(timestamp):
    return datetime.datetime.fromtimestamp(timestamp, datetime.timezone.utc).strftime("%Y-%m-%d")


def _server_quote(name):
    return "mcpServers.%s" % name


def _active_servers(h):
    disabled = {n for _, n in _server_lists(h)["disabledMcpjsonServers"]}
    return [name for name in _servers(h) if name not in disabled]


def m1_server_active(h, finding):
    """Whether the server of an M1 finding is still configured and not disabled; raises Skip
    when that cannot be read. Rerunning m1 after a fix tells nothing: it counts sessions since
    .mcp.json last changed, so the edit itself silences it."""
    return finding["locations"][0]["quote"] in {report.redact(_server_quote(name))
                                                for name in _active_servers(h)}


def m1(h):
    servers = _active_servers(h)
    if not servers:
        return []
    since = _since(h)
    sessions = _sessions(h, _checkouts(h), since)
    if sessions:
        h.transcripts = {"sessions": len(sessions),
                         "first": _day(min(s[0] for s in sessions)),
                         "last": _day(max(s[1] for s in sessions))}
    if len(sessions) < MIN_SESSIONS:
        raise Skip("only %d local sessions since .mcp.json last changed on %s (need %d)"
                   % (len(sessions), _day(since), MIN_SESSIONS))
    called = [name for _, _, calls in sessions for name in calls]
    period = "%(sessions)d sessions from %(first)s to %(last)s" % h.transcripts
    out = []
    for name in servers:
        prefix = "mcp__%s__" % normalize_server(name)
        if any(c.startswith(prefix) for c in called):
            continue
        out.append(finding("M1", "warning", "MCP server is never called",
                           [(".mcp.json", None, _server_quote(name))],
                           "No call to this server in the local transcripts: %s." % period,
                           "Remove the server if the project no longer needs it; its tool "
                           "definitions take context in every session."))
    return out


def m2(h):
    servers = _servers(h)
    lists = _server_lists(h)
    out = []
    for rel, name in lists["disabledMcpjsonServers"]:
        if name in servers:
            out.append(finding("M2", "warning", "Disabled MCP server is still configured",
                               [(".mcp.json", None, _server_quote(name)),
                                (rel, None, "disabledMcpjsonServers: %s" % name)],
                               "The server is defined in .mcp.json but disabled in settings.",
                               "Remove the server from .mcp.json if it is not used."))
    for key, entries in lists.items():
        for rel, name in entries:
            if name not in servers:
                out.append(finding("M2", "warning", "Settings name an MCP server .mcp.json lacks",
                                   [(rel, None, "%s: %s" % (key, name))],
                                   ".mcp.json defines no server of that name.",
                                   "Remove the name from %s." % key))
    return out


def _secret_name(key):
    for split in CAMEL:
        key = split.sub(r"\1_\2", key)
    return bool(SECRET_WORD.search(key)) and not NOT_SECRET.search(key)


def _literal_secret(key, value):
    if not isinstance(value, str):
        return False
    value = DEFAULT.sub(r"\1", value)
    literal = REFERENCE.sub("", value).strip()
    if not literal:
        return False
    if report.TOKEN.search(literal):
        return True
    if AUTHORIZATION.match(key):
        if REFERENCE.search(value):
            return False
        literal = literal.split(None, 1)[-1]
    elif not _secret_name(key):
        return False
    return len(literal) >= MIN_SECRET_CHARS


def unchecked_for_secrets(h):
    """{file: reason} of the SECRET_FILES m3 stays silent about without having checked them."""
    out = {}
    for rel in SECRET_FILES:
        parsed = h.json.get(rel)
        if h.exists(rel) and (parsed is None or parsed.state == "error"):
            out[rel] = "cannot be read as JSON, so it cannot be checked for secrets"
    return out


def m3(h):
    places = []
    for name, server in _servers(h, skip=False).items():
        for field in ("env", "headers"):
            values = server.get(field) if isinstance(server, dict) else None
            if isinstance(values, dict):
                places += [(".mcp.json", "mcpServers.%s.%s.%s" % (name, field, k), k, v)
                           for k, v in values.items()]
    for rel in SETTINGS:
        env = h.json_get(rel, "env", dict, skip=False) or {}
        places += [(rel, "env.%s" % k, k, v) for k, v in env.items()]
    out = []
    for rel, path, key, value in places:
        if not _literal_secret(key, value):
            continue
        if rel in LOCAL_FILES:
            severity, detail = "warning", ("Set the variable outside this file, such as in your "
                                           "shell; rotate the value if the file was ever committed.")
        else:
            severity, detail = "error", ("Move the value to an environment variable and reference "
                                         "it as ${VAR}; rotate it if the file was committed.")
        out.append(finding("M3", severity, "A secret is written as a literal value",
                           [(rel, None, path)],
                           "The value looks like it holds a token or password, not only a "
                           "${VAR} reference. The value is not shown.", detail))
    return out
