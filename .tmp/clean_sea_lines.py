import json
from shapely.geometry import Polygon
from shapely.ops import unary_union

path = r"k:\Warroom\warroom\data\board_tiles.json"
with open(path, "r", encoding="utf-8") as f:
    data = json.load(f)
by_id = {t["id"]: t for t in data["tiles"]}

targets = ["A-18", "A-10", "A-11", "A-12", "A-3", "A-4", "P-0"]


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


for tid in targets:
    t = by_id[tid]
    old_n = len(t["polygons"])
    polys = [Polygon(r).buffer(0) for r in t["polygons"] if len(r) >= 3]
    merged = unary_union(polys).buffer(0.005).buffer(-0.005).buffer(0)
    rings = shape_to_rings(merged)
    if rings:
        t["polygons"] = rings
        t["outlines"] = rings
    print(f"{tid:5s}: {old_n:3d} rings -> {len(t['polygons']):3d} rings")

with open(path, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)
