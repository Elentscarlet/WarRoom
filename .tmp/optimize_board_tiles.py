import json
import math
import os
from collections import defaultdict

DATA_PATH = r"k:\Warroom\warroom\data\board_tiles.json"
MIN_DIST = 0.07   # ~1.6 px at 8192x4096
RDP_TOL = 0.035


def pt_key(p):
    return (round(p[0], 4), round(p[1], 4))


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


def decimate_arc(pts, min_dist, tol):
    if len(pts) <= 2:
        return pts
    # Keep first and last; drop intermediate points closer than min_dist to last kept
    kept = [pts[0]]
    for p in pts[1:-1]:
        if math.hypot(p[0] - kept[-1][0], p[1] - kept[-1][1]) >= min_dist:
            kept.append(p)
    # If the penultimate kept point is too close to the last pinned point, drop it
    if len(kept) >= 2 and math.hypot(pts[-1][0] - kept[-1][0], pts[-1][1] - kept[-1][1]) < min_dist * 0.5:
        kept.pop()
    kept.append(pts[-1])
    return rdp(kept, tol)


old_size = os.path.getsize(DATA_PATH)
with open(DATA_PATH, "r", encoding="utf-8") as f:
    data = json.load(f)

tiles = data["tiles"]
old_pts = sum(len(r) for t in tiles for r in t.get("polygons", []))

owners = defaultdict(set)
for t in tiles:
    tid = t["id"]
    for field in ("polygons", "outlines"):
        for r in t.get(field, []):
            for p in r:
                owners[pt_key(p)].add(tid)

arc_cache = {}


def optimize_ring(ring, min_dist, tol):
    n = len(ring)
    if n <= 4:
        return ring
    keys = [pt_key(p) for p in ring]
    ring_owners = [frozenset(owners[k]) for k in keys]
    pinned = [False] * n
    for i in range(n):
        prev_o = ring_owners[(i - 1) % n]
        next_o = ring_owners[(i + 1) % n]
        cur_o = ring_owners[i]
        if len(cur_o) >= 3 or cur_o != prev_o or cur_o != next_o:
            pinned[i] = True

    pin_indices = [i for i, v in enumerate(pinned) if v]
    if not pin_indices:
        far = max(range(1, n), key=lambda k: math.hypot(ring[k][0] - ring[0][0], ring[k][1] - ring[0][1]))
        part1 = decimate_arc(ring[0 : far + 1], min_dist, tol)
        part2 = decimate_arc(ring[far:] + [ring[0]], min_dist, tol)
        res = part1[:-1] + part2[:-1]
        return res if len(res) >= 3 else ring

    out = []
    m = len(pin_indices)
    for idx in range(m):
        start = pin_indices[idx]
        end = pin_indices[(idx + 1) % m]
        arc = ring[start : end + 1] if end > start else ring[start:] + ring[: end + 1]
        if len(arc) <= 2:
            out.extend(arc[:-1])
            continue
        k0, k1 = pt_key(arc[0]), pt_key(arc[-1])
        rev = k1 < k0
        norm_arc = list(reversed(arc)) if rev else arc
        cache_key = (pt_key(norm_arc[0]), pt_key(norm_arc[-1]), len(norm_arc), ring_owners[start], ring_owners[end], min_dist)
        if cache_key not in arc_cache:
            arc_cache[cache_key] = decimate_arc(norm_arc, min_dist, tol)
        simp = list(reversed(arc_cache[cache_key])) if rev else arc_cache[cache_key]
        out.extend(simp[:-1])
    return out if len(out) >= 3 else ring


for t in tiles:
    is_island = t.get("kind") == "island" or t.get("island_marker", False)
    md = MIN_DIST * 0.4 if is_island else MIN_DIST
    tol = RDP_TOL * 0.4 if is_island else RDP_TOL
    for field in ("polygons", "outlines"):
        rings = t.get(field)
        if not rings:
            continue
        new_rings = []
        for r in rings:
            sr = optimize_ring(r, md, tol)
            if len(sr) >= 3:
                new_rings.append([[round(p[0], 4), round(p[1], 4)] for p in sr])
        if new_rings:
            t[field] = new_rings

new_pts = sum(len(r) for t in tiles for r in t.get("polygons", []))

with open(DATA_PATH, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)

new_size = os.path.getsize(DATA_PATH)
print(f"Points: {old_pts} -> {new_pts} ({100.0 * new_pts / old_pts:.1f}%)")
print(f"Size: {old_size / 1024 / 1024:.2f} MB -> {new_size / 1024 / 1024:.2f} MB")
