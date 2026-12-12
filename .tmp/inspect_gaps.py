import json
from shapely.geometry import Polygon, MultiPolygon, box
from shapely.ops import unary_union

path = r"k:\Warroom\warroom\data\board_tiles.json"
data = json.load(open(path, encoding="utf-8"))
by_id = {t["id"]: t for t in data["tiles"]}

shapes = {}
for t in data["tiles"]:
    tid = t["id"]
    if t.get("kind") == "island" or t.get("island_marker", False):
        continue
    polys = []
    for r in t.get("polygons", []):
        if len(r) < 3:
            continue
        # Wrap into [-180, 180] by splitting or unwrapping if needed
        p = Polygon(r).buffer(0)
        if not p.is_empty and p.area > 1e-6:
            # If polygon extends past 180, clip and wrap the >180 part to -180..
            if p.bounds[2] > 180.0:
                p_east = p.intersection(box(-180.0, -90.0, 180.0, 90.0))
                p_wrap = p.intersection(box(180.0, -90.0, 360.0, 90.0))
                if not p_wrap.is_empty:
                    from shapely.affinity import translate
                    p_wrap = translate(p_wrap, xoff=-360.0)
                    p = unary_union([p_east, p_wrap]).buffer(0)
                else:
                    p = p_east
            polys.append(p)
    if polys:
        shapes[tid] = unary_union(polys).buffer(0)

u = unary_union(list(shapes.values())).buffer(0)
geoms = [u] if isinstance(u, Polygon) else list(u.geoms)
holes = []
for g in geoms:
    for interior in g.interiors:
        hp = Polygon(interior).buffer(0)
        if hp.area > 1e-4:
            holes.append(hp)

holes.sort(key=lambda h: h.area, reverse=True)
print("Total interior holes:", len(holes))
for i, h in enumerate(holes[:25]):
    c = h.centroid
    print(f"  hole {i:2d}: area={h.area:8.3f} center=({c.x:6.2f}, {c.y:6.2f}) bounds={tuple(round(x,2) for x in h.bounds)}")
