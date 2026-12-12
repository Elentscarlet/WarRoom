import json
from shapely.geometry import Polygon
from shapely.ops import unary_union

path = r"k:\Warroom\warroom\data\board_tiles.json"
with open(path, "r", encoding="utf-8") as f:
    data = json.load(f)
by_id = {t["id"]: t for t in data["tiles"]}


def unwrap_ring(r):
    return [[p[0] + 360.0 if p[0] < 0 else p[0], p[1]] for p in r]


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


p1 = unary_union([Polygon(r).buffer(0) for r in by_id["P-1"]["polygons"] if len(r) >= 3]).buffer(0)
p2_polys = [Polygon(unwrap_ring(r)).buffer(0) for r in by_id["P-2"]["polygons"] if len(r) >= 3]
p2 = unary_union(p2_polys).buffer(0)

overlap_area = p1.intersection(p2).area
p2_clean = p2.difference(p1).buffer(0.002).buffer(-0.002).buffer(0)
# Ensure exact non-overlap after closing buffer
p2_clean = p2_clean.difference(p1).buffer(0)

rings_p2 = shape_to_rings(p2_clean)
by_id["P-2"]["polygons"] = rings_p2
by_id["P-2"]["outlines"] = rings_p2

with open(path, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)

print(f"Overlap area before: {overlap_area:.4f}, after: {p1.intersection(p2_clean).area:.6f}")
print(f"P-2 rings: {len(rings_p2)}, bounds: {tuple(round(x, 2) for x in p2_clean.bounds)}")
