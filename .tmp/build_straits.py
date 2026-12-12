import json
from collections import defaultdict
from shapely.geometry import Polygon
from shapely.ops import unary_union, nearest_points

bt = json.load(open(r"k:\Warroom\warroom\data\board_tiles.json", encoding="utf-8"))
by_id = {t["id"]: t for t in bt["tiles"]}

def to_shape(tid):
    polys = []
    for r in by_id[tid]["polygons"]:
        if len(r) < 3:
            continue
        # Normalize ring into [-180, 180] if all points are > 180
        avg_x = sum(p[0] for p in r) / len(r)
        nr = [[p[0] - 360.0 if avg_x > 180.0 else p[0], p[1]] for p in r]
        polys.append(Polygon(nr).buffer(0))
    return unary_union(polys).buffer(0)

straits_def = [
    ("M-1", "A-15", "直布罗陀海峡"),
    ("M-3", "M-4", "土耳其海峡"),
    ("A-5", "A-6", "丹麦海峡"),
    ("M-3", "M-5", "苏伊士运河"),
    ("J9", "J10", "马六甲海峡"),
    ("P-7", "A-12", "巴拿马运河"),
]

edges = []
adj = defaultdict(list)
for a, b, name in straits_def:
    sa, sb = to_shape(a), to_shape(b)
    pa, pb = nearest_points(sa, sb)
    # Extend slightly into each tile so both ends are clearly visible inside the tiles
    dx, dy = pb.x - pa.x, pb.y - pa.y
    dist = (dx * dx + dy * dy) ** 0.5
    if dist < 0.8:
        # Use a short visual span around midpoint along the normal/direction
        ux, uy = (dx / dist, dy / dist) if dist > 1e-4 else (1.0, 0.0)
        mx, my = (pa.x + pb.x) * 0.5, (pa.y + pb.y) * 0.5
        ax, ay = mx - ux * 0.8, my - uy * 0.8
        bx, by = mx + ux * 0.8, my + uy * 0.8
    else:
        ax, ay, bx, by = pa.x, pa.y, pb.x, pb.y
    edges.append({
        "a": a,
        "b": b,
        "name_zh": name,
        "from": [round(ax, 4), round(ay, 4)],
        "to": [round(bx, 4), round(by, 4)],
    })
    adj[a].append(b)
    adj[b].append(a)

out = {
    "version": 1,
    "edge_count": len(edges),
    "edges": edges,
    "adjacency": dict(sorted(adj.items())),
}

out_path = r"k:\Warroom\warroom\data\straits.json"
with open(out_path, "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=2)

for e in edges:
    print(e["a"], "<->", e["b"], e["name_zh"], e["from"], "->", e["to"])
