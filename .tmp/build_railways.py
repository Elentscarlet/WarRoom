import json
from collections import defaultdict

raw = """
G1-G2
G1-G3
G1-G4
G1-G8
G1-T1
G1-T2
G3-T1
G3-N11
T1-T2
T2-G5
G4-G6
G4-G5
G4-G7
G5-G6
G5-N14
N14-B16
B16-B17
B17-B18
G6-R6,R5
G7-R4,R5,G8
G8-R4
R4-G9,R3,R5
G9-N10
N10-G10
R1-R2,R5,R7,R8,R11
R2-R3,R12
R6-R7
R11-R13
R13-R14
R14-R16
J2-J3
J3-J4
J4-C1,J5
C1-C2
B21-B23
B22-B23
B23-B24
U1-U2,B29
U2-N1,U3,B28,B29
U3-B28,N1
B28-B29
G11-G12
G12-G13
B10-B9
B9-B8
""".strip().splitlines()

bt = json.load(open(r"k:\Warroom\warroom\data\board_tiles.json", encoding="utf-8"))
by_id = {t["id"]: t for t in bt["tiles"]}

edge_set = set()
adj = defaultdict(set)
for line in raw:
    a, rest = line.split("-")
    a = a.strip()
    for b in rest.split(","):
        b = b.strip()
        assert a in by_id and b in by_id, (a, b)
        assert b in by_id[a]["neighbors"], (a, b)
        pair = tuple(sorted((a, b)))
        edge_set.add(pair)
        adj[a].add(b)
        adj[b].add(a)

out = {
    "version": 1,
    "edge_count": len(edge_set),
    "node_count": len(adj),
    "edges": [list(e) for e in sorted(edge_set)],
    "adjacency": {k: sorted(v) for k, v in sorted(adj.items())},
}

out_path = r"k:\Warroom\warroom\data\railways.json"
with open(out_path, "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=2)

print(f"Saved {out_path}: {out['edge_count']} edges, {out['node_count']} nodes")
