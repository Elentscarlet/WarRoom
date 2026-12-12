import json
import re

bt = json.load(open(r"k:\Warroom\warroom\data\board_tiles.json", encoding="utf-8"))
valid_ids = {t["id"] for t in bt["tiles"]}

adj = {}
dups = []
self_loops = []
unknown = []
syntax_issues = []

with open(r"k:\Warroom\neighbors_draft.md", encoding="utf-8") as f:
    for lineno, line in enumerate(f, 1):
        if not line.startswith("| `"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 5:
            syntax_issues.append((lineno, "bad columns", line.strip()))
            continue
        tid_col = parts[1]
        m = re.match(r"^`([^`]+)`", tid_col)
        if not m:
            syntax_issues.append((lineno, "bad id", tid_col))
            continue
        tid = m.group(1)
        nb_col = parts[4]
        nbs = re.findall(r"`([^`]+)`", nb_col)
        if nb_col.count("`") % 2 != 0:
            syntax_issues.append((lineno, tid, "unclosed backtick: " + nb_col))
        for n in nbs:
            n_clean = n.strip()
            if n_clean != n:
                syntax_issues.append((lineno, tid, "whitespace in id: " + repr(n)))
            if n_clean == tid:
                self_loops.append((lineno, tid))
            if n_clean not in valid_ids:
                unknown.append((lineno, tid, n_clean))
        if len(nbs) != len(set(nbs)):
            dups.append((lineno, tid, [x for x in nbs if nbs.count(x) > 1]))
        adj[tid] = [n.strip() for n in nbs]

print("Parsed tiles:", len(adj), "Expected:", len(valid_ids))
print("Missing tiles:", valid_ids - set(adj.keys()))
print("Extra tiles:", set(adj.keys()) - valid_ids)
print("Syntax issues:", syntax_issues)
print("Self loops:", self_loops)
print("Unknown IDs:", unknown)
print("Duplicates in row:", dups)

asym = []
for u, nbs in sorted(adj.items()):
    for v in nbs:
        if v in adj and u not in adj[v]:
            asym.append((u, v))
print("Asymmetric edges:", len(asym))
for a in asym:
    print(" ", a[0], "->", a[1])
