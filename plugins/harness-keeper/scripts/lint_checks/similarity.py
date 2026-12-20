"""C13 candidates: near-identical paragraphs in different skills, for inspect to judge."""
import difflib

import report

from .harness import SKILL_FILE, finding

MIN_CHARS = 120
MIN_RATIO = 0.85


def _paragraphs(md):
    out, lines, start = [], [], None
    for lineno, line in md.body + [(None, "")]:
        if line.strip():
            if start is None:
                start = lineno
            lines.append(line)
            continue
        if lines:
            text = report.normalize_quote(" ".join(lines))
            if len(text) >= MIN_CHARS:
                out.append((start, text))
        lines, start = [], None
    return out


def c13(h):
    items = []
    for rel in h.md_files():
        m = SKILL_FILE.match(rel)
        if m:
            items += [(m.group(1), rel, line, text) for line, text in _paragraphs(h.markdown[rel])]
    parent = list(range(len(items)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    matcher = difflib.SequenceMatcher(None, autojunk=False)
    for j in range(len(items)):
        b = items[j][3]
        matcher.set_seq2(b)
        for i in range(j):
            a = items[i][3]
            if items[i][0] == items[j][0] or root(i) == root(j) \
                    or min(len(a), len(b)) * 2 / (len(a) + len(b)) < MIN_RATIO:
                continue
            matcher.set_seq1(a)
            if matcher.quick_ratio() >= MIN_RATIO and matcher.ratio() >= MIN_RATIO:
                parent[root(j)] = root(i)
    clusters = {}
    for i in range(len(items)):
        clusters.setdefault(root(i), []).append(items[i])
    out = []
    for members in clusters.values():
        skills = {m[0] for m in members}
        if len(skills) < 2:
            continue
        out.append(finding("C13", "info", "Similar paragraphs in several skills",
                           [(rel, line, text) for _, rel, line, text in members],
                           "%d paragraphs across %d skills are at least %d%% similar."
                           % (len(members), len(skills), MIN_RATIO * 100),
                           "inspect judges whether they are copies that diverged and should "
                           "share one source."))
    return out
