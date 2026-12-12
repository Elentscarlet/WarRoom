import json
from collections import defaultdict
from shapely.affinity import translate
from shapely.geometry import Polygon, box
from shapely.ops import unary_union
from shapely.strtree import STRtree

DATA_PATH = r"k:\Warroom\warroom\data\board_tiles.json"
with open(DATA_PATH, "r", encoding="utf-8") as f:
    data = json.load(f)

by_id = {t["id"]: t for t in data["tiles"]}

shapes = {}
wrapped_tids = set()

for t in data["tiles"]:
    tid = t["id"]
    if t.get("kind") == "island" or t.get("island_marker", False):
        continue
    polys = []
    for r in t.get("polygons", []):
        if len(r) < 3:
            continue
        p = Polygon(r).buffer(0)
        if not p.is_empty and p.area > 1e-6:
            if p.bounds[2] > 180.0:
                wrapped_tids.add(tid)
                p_east = p.intersection(box(-180.0, -90.0, 180.0, 90.0))
                p_wrap = p.intersection(box(180.0, -90.0, 360.0, 90.0))
                if not p_wrap.is_empty:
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
        if hp.area > 1e-5:
            holes.append(hp)

tids = list(shapes.keys())
geom_list = [shapes[tid] for tid in tids]
tree = STRtree(geom_list)

assigned = defaultdict(list)
unassigned = 0

for hp in holes:
    cand_indices = tree.query(hp.buffer(0.05))
    best_tid = None
    best_score = -1.0
    hb = hp.boundary
    for idx in cand_indices:
        tid = tids[idx]
        g = geom_list[idx]
        try:
            score = hb.intersection(g.boundary).length
            if score == 0.0:
                score = hp.buffer(0.02).intersection(g).area
        except Exception:
            score = hp.buffer(0.02).intersection(g).area
        if score > best_score:
            best_score = score
            best_tid = tid
    if best_tid is not None and best_score > 0.0:
        assigned[best_tid].append(hp)
    else:
        unassigned += 1


def shape_to_rings(geom, min_area=0.002):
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


updated_tiles = 0
for tid, hlist in assigned.items():
    merged = unary_union([shapes[tid]] + hlist).buffer(0)
    if tid in wrapped_tids:
        # Unwrap negative longitudes back to >180 for P-2
        p_east = merged.intersection(box(0.0, -90.0, 180.0, 90.0))
        p_west = merged.intersection(box(-180.0, -90.0, 0.0, 90.0))
        parts = []
        if not p_east.is_empty:
            parts.append(p_east)
        if not p_west.is_empty:
            parts.append(translate(p_west, xoff=360.0))
        merged = unary_union(parts).buffer(0)
    rings = shape_to_rings(merged)
    if rings:
        by_id[tid]["polygons"] = rings
        if by_id[tid].get("kind") == "sea":
            by_id[tid]["outlines"] = rings
        updated_tiles += 1

with open(DATA_PATH, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)

print(f"Holes found: {len(holes)}, filled: {len(holes) - unassigned}, unassigned: {unassigned}, updated tiles: {updated_tiles}")
