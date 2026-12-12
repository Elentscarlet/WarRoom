import json
from shapely.geometry import Polygon
from shapely.ops import unary_union

DATA_PATH = r"k:\Warroom\warroom\data\board_tiles.json"
with open(DATA_PATH, "r", encoding="utf-8") as f:
    data = json.load(f)

by_id = {t["id"]: t for t in data["tiles"]}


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


def shape_to_rings(geom, min_area=0.005):
    if geom.is_empty:
        return []
    parts = [geom] if isinstance(geom, Polygon) else [g for g in getattr(geom, "geoms", []) if isinstance(g, Polygon)]
    rings = []
    for p in parts:
        if p.area < min_area:
            continue
        coords = list(p.exterior.coords)
        if len(coords) >= 4 and coords[0] == coords[-1]:
            coords = coords[:-1]
        if len(coords) >= 3:
            rings.append([[round(x, 4), round(y, 4)] for x, y in coords])
    return rings


# 1. Fix P-2 specifically (unwrap around center 166.0, dissolve seams, subtract P-1)
p1_polys = [Polygon(r).buffer(0) for r in by_id["P-1"]["polygons"] if len(r) >= 3]
p1_shape = unary_union(p1_polys).buffer(0)

p2_polys = [Polygon(unwrap_ring_continuous(r, 166.0)).buffer(0) for r in by_id["P-2"]["polygons"] if len(r) >= 3]
p2_merged = unary_union(p2_polys).buffer(0.005).buffer(-0.005).buffer(0)
p2_merged = p2_merged.difference(p1_shape).buffer(0)
p2_rings = shape_to_rings(p2_merged)
by_id["P-2"]["polygons"] = p2_rings
by_id["P-2"]["outlines"] = p2_rings
print(f"P-2 fixed: {len(p2_rings)} rings, overlap with P-1: {p1_shape.intersection(p2_merged).area:.6f}")

# 2. Dissolve horizontal seams across all other sea tiles and multi-ring land tiles (without interiors)
cleaned_count = 0
for t in data["tiles"]:
    tid = t["id"]
    if tid == "P-2" or t.get("kind") == "island" or t.get("island_marker", False):
        continue
    if len(t.get("polygons", [])) <= 1:
        continue
    ref_lon = float(t.get("center", [0.0, 0.0])[0])
    polys = [Polygon(unwrap_ring_continuous(r, ref_lon)).buffer(0) for r in t["polygons"] if len(r) >= 3]
    if not polys:
        continue
    merged = unary_union(polys).buffer(0.005).buffer(-0.005).buffer(0)
    parts = [merged] if isinstance(merged, Polygon) else [g for g in getattr(merged, "geoms", []) if isinstance(g, Polygon)]
    # For land/impassable tiles, skip if merging would swallow an interior hole (like an inland sea)
    if t.get("kind") != "sea" and any(len(p.interiors) > 0 for p in parts):
        continue
    rings = shape_to_rings(merged)
    if rings and len(rings) < len(t["polygons"]):
        old_n = len(t["polygons"])
        t["polygons"] = rings
        if t.get("kind") == "sea":
            t["outlines"] = rings
        cleaned_count += 1
        if old_n > 15:
            print(f"  {tid:6s}: {old_n:3d} -> {len(rings):3d} rings")

with open(DATA_PATH, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)

print(f"Total tiles cleaned: {cleaned_count}")
