def parse(text):
    """The entries of `git worktree list --porcelain -z` output, main worktree first.

    Each entry maps a field name to its value: `worktree`, `HEAD`, `branch`, and the
    flags `bare`, `detached`, `locked` and `prunable`, whose value is their reason or "".
    """
    entries, current = [], {}
    for field in text.split("\0"):
        if not field:
            if current:
                entries.append(current)
            current = {}
            continue
        key, _, value = field.partition(" ")
        current[key] = value
    return entries
