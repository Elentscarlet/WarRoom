import json
import math
import re

bt = json.load(open(r"k:\Warroom\warroom\data\board_tiles.json", encoding="utf-8"))
by_id = {t["id"]: t for t in bt["tiles"]}

# Parse neighbors_draft.md
draft_adj = {}
with open(r"k:\Warroom\neighbors_draft.md", encoding="utf-8") as f:
    for line in f:
        if not line.startswith("| `"):
            continue
        parts = [p.strip() for p in line.split("|")]
        tid = re.match(r"^`([^`]+)`", parts[1]).group(1)
        nbs = set(re.findall(r"`([^`]+)`", parts[4]))
        draft_adj[tid] = nbs


def bbox(tile):
    pts = [p for r in tile.get("polygons", []) for p in r]
    lons = [p[0] for p in pts]
    lats = [p[1] for p in pts]
    return (min(lons), max(lons), min(lats), max(lats))


def tiles_close(a, b, tol=0.15):
    # Quick bbox check with wrap
    ax0, ax1, ay0, ay1 = bbox(a)
    bx0, bx1, by0, by1 = bbox(b)
    if ay1 + tol < by0 or by1 + tol < ay0:
        return False
    # Check min distance between vertices/segments (approximate via vertices + sampled midpoints)
    pts_a = [p for r in a["polygons"] for p in r]
    pts_b = [p for r in b["polygons"] for p in r]
    # Also include midpoints of edges in case one side is sparser
    def seg_samples(tile):
        res = []
        for r in tile["polygons"]:
            n = len(r)
            for i in range(n):
                x0, y0 = r[i]
                x1, y1 = r[(i + 1) % n]
                res.append((x0, y0))
                if math.hypot(x1 - x0, y1 - y0) > 0.2:
                    res.append(((x0 + x1) * 0.5, (y0 + y1) * 0.5))
        return res

    sa = seg_samples(a)
    sb = seg_samples(b)
    tol2 = tol * tol
    for xa, ya in sa:
        for xb, yb in sb:
            dy = ya - yb
            if abs(dy) > tol:
                continue
            dx = ((xa - xb + 180.0) % 360.0) - 180.0
            if dx * dx + dy * dy <= tol2:
                return True
    return False


# Compare non-island pairs
non_islands = [tid for tid, t in by_id.items() if t.get("kind") != "island" and not t.get("island_marker", False)]
non_islands.sort()

missing_touch = []  # In draft_adj, but polygons don't touch!
extra_touch = []    # Polygons touch, but NOT in draft_adj!

for i, u in enumerate(non_islands):
    tu = by_id[u]
    for v in non_islands[i + 1 :]:
        tv = by_id[v]
        in_draft = v in draft_adj[u]
        close = tiles_close(tu, tv, tol=0.25)
        if in_draft and not close:
            missing_touch.append((u, v, tu.get("name_zh", ""), tv.get("name_zh", "")))
        elif not in_draft and close:
            # Check stricter tol for extra_touch (actual shared edge <= 0.08 deg)
            if tiles_close(tu, tv, tol=0.06):
                extra_touch.append((u, v, tu.get("name_zh", ""), tv.get("name_zh", "")))

print("In draft_adj but polygons > 0.25 deg apart:", len(missing_touch))
for x in missing_touch:
    print("  MISSING_TOUCH:", x[0], x[2], "<->", x[1], x[3])

print("Polygons <= 0.06 deg apart but NOT in draft_adj:", len(extra_touch))
for x in extra_touch:
    print("  EXTRA_TOUCH:", x[0], x[2], "<->", x[1], x[3])
