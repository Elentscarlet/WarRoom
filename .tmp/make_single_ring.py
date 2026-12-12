import json
from shapely.geometry import Polygon
from shapely.ops import unary_union

DATA_PATH = r"k:\Warroom\warroom\data\board_tiles.json"
with open(DATA_PATH, "r", encoding="utf-8") as f:
    data = json.load(f)


def unwrap_ring_continuous(r, ref_lon):
    out = []
    prev_x = None
    for lon, lat in r:
        x = lon
        if prev_x is None:
            while x - ref_lon > 180.0:
                x -= 360.0
            while ref_lon - x > 180.0:
                x += 360.0
        else:
            while x - prev_x > 180.0:
                x -= 360.0
            while prev_x - x > 180.0:
                x += 360.0
        prev_x = x
        out.append([x, lat])
    return out


def ring_area(r):
    n = len(r)
    if n < 3:
        return 0.0
    return abs(sum(r[i][0] * r[(i + 1) % n][1] - r[(i + 1) % n][0] * r[i][1] for i in range(n))) * 0.5


for t in data["tiles"]:
    rings = t.get("polygons", [])
    if len(rings) <= 1:
        if t.get("kind") == "sea" and rings:
            t["outlines"] = rings
        continue

    if t.get("kind") == "sea":
        ref_lon = float(t.get("center", [0.0, 0.0])[0])
        polys = [Polygon(unwrap_ring_continuous(r, ref_lon)).buffer(0) for r in rings if len(r) >= 3]
        if polys:
            merged = unary_union(polys).buffer(0.05).buffer(-0.05).buffer(0)
            parts = [merged] if isinstance(merged, Polygon) else [g for g in getattr(merged, "geoms", []) if isinstance(g, Polygon)]
            if parts:
                best = max(parts, key=lambda p: p.area)
                coords = list(best.exterior.coords)
                if len(coords) >= 4 and coords[0] == coords[-1]:
                    coords = coords[:-1]
                if len(coords) >= 3:
                    single = [[[round(x, 4), round(y, 4)] for x, y in coords]]
                    t["polygons"] = single
                    t["outlines"] = single
                    continue

    # Non-sea (or fallback): keep single largest ring
    best_r = max((r for r in rings if len(r) >= 3), key=ring_area, default=rings[0])
    t["polygons"] = [best_r]
    if "outlines" in t:
        t["outlines"] = [best_r]

with open(DATA_PATH, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)

multi = [t["id"] for t in data["tiles"] if len(t.get("polygons", [])) != 1]
total_pts = sum(len(r) for t in data["tiles"] for r in t.get("polygons", []))
print("Tiles != 1 ring:", multi, "Total points:", total_pts)
