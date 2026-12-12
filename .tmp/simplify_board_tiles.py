import json
import math
from collections import defaultdict

DATA_PATH = r"k:\Warroom\warroom\data\board_tiles.json"
TOLERANCE = 0.04  # ~0.9 px at 8192x4096
MIN_RING_AREA = 0.01  # sq degrees (~5 px^2 at equator)


def ring_area(ring):
    n = len(ring)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return abs(s) * 0.5


def point_seg_dist(p, a, b):
    px, py = p
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    if dx == 0.0 and dy == 0.0:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def rdp(pts, tol):
    if len(pts) <= 2:
        return pts
    stack = [(0, len(pts) - 1)]
    keep = [False] * len(pts)
    keep[0] = True
    keep[-1] = True
    while stack:
        i, j = stack.pop()
        if j - i <= 1:
            continue
        max_d = -1.0
        far = -1
        a, b = pts[i], pts[j]
        for k in range(i + 1, j):
            d = point_seg_dist(pts[k], a, b)
            if d > max_d:
                max_d = d
                far = k
        if max_d > tol and far >= 0:
            keep[far] = True
            stack.append((i, far))
            stack.append((far, j))
    return [pts[k] for k in range(len(pts)) if keep[k]]


def pt_key(p):
    return (round(p[0], 4), round(p[1], 4))


with open(DATA_PATH, "r", encoding="utf-8") as f:
    data = json.load(f)

tiles = data["tiles"]
old_pts_total = sum(len(r) for t in tiles for r in t.get("polygons", []))
old_rings_total = sum(len(t.get("polygons", [])) for t in tiles)

# 1. Remove tiny sliver rings (keep at least the largest ring per tile)
for t in tiles:
    for field in ("polygons", "outlines"):
        rings = t.get(field)
        if not rings:
            continue
        kept = [r for r in rings if len(r) >= 3 and ring_area(r) >= MIN_RING_AREA]
        if not kept:
            # Keep the single largest ring
            best = max(rings, key=lambda r: ring_area(r) if len(r) >= 3 else 0.0)
            kept = [best] if len(best) >= 3 else rings[:1]
        t[field] = kept

# 2. Build vertex ownership map for topology-safe simplification
owners = defaultdict(set)
for t in tiles:
    tid = t["id"]
    for field in ("polygons", "outlines"):
        for r in t.get(field, []):
            for p in r:
                owners[pt_key(p)].add(tid)

arc_cache = {}


def simplify_ring_topo(ring, tol):
    n = len(ring)
    if n <= 4:
        return ring
    keys = [pt_key(p) for p in ring]
    ring_owners = [frozenset(owners[k]) for k in keys]
    # A vertex is pinned if its ownership differs from either neighbor or >= 3 tiles meet
    pinned = [False] * n
    for i in range(n):
        prev_o = ring_owners[(i - 1) % n]
        next_o = ring_owners[(i + 1) % n]
        cur_o = ring_owners[i]
        if len(cur_o) >= 3 or cur_o != prev_o or cur_o != next_o:
            pinned[i] = True

    pin_indices = [i for i, v in enumerate(pinned) if v]
    if not pin_indices:
        # Closed single-owner ring (e.g. island or coastline loop): split at farthest point from 0
        far = max(range(1, n), key=lambda k: math.hypot(ring[k][0] - ring[0][0], ring[k][1] - ring[0][1]))
        part1 = rdp(ring[0 : far + 1], tol)
        part2 = rdp(ring[far:] + [ring[0]], tol)
        res = part1[:-1] + part2[:-1]
        return res if len(res) >= 3 else ring

    out = []
    m = len(pin_indices)
    for idx in range(m):
        start = pin_indices[idx]
        end = pin_indices[(idx + 1) % m]
        if end > start:
            arc = ring[start : end + 1]
        else:
            arc = ring[start:] + ring[: end + 1]
        if len(arc) <= 2:
            out.extend(arc[:-1])
            continue
        k0, k1 = pt_key(arc[0]), pt_key(arc[-1])
        rev = k1 < k0
        norm_arc = list(reversed(arc)) if rev else arc
        cache_key = (pt_key(norm_arc[0]), pt_key(norm_arc[-1]), len(norm_arc), ring_owners[start], ring_owners[end])
        if cache_key not in arc_cache:
            arc_cache[cache_key] = rdp(norm_arc, tol)
        simp = list(reversed(arc_cache[cache_key])) if rev else arc_cache[cache_key]
        out.extend(simp[:-1])
    return out if len(out) >= 3 else ring


for t in tiles:
    tol = TOLERANCE * 0.5 if t.get("kind") == "island" else TOLERANCE
    for field in ("polygons", "outlines"):
        rings = t.get(field)
        if not rings:
            continue
        new_rings = []
        for r in rings:
            sr = simplify_ring_topo(r, tol)
            if len(sr) >= 3:
                new_rings.append([[round(p[0], 4), round(p[1], 4)] for p in sr])
        if new_rings:
            t[field] = new_rings

new_pts_total = sum(len(r) for t in tiles for r in t.get("polygons", []))
new_rings_total = sum(len(t.get("polygons", [])) for t in tiles)

with open(DATA_PATH, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)

print(f"Rings: {old_rings_total} -> {new_rings_total}")
print(f"Points: {old_pts_total} -> {new_pts_total} ({100.0 * new_pts_total / old_pts_total:.1f}%)")
