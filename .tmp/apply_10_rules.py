import json
import math
import re
from shapely.geometry import Polygon, MultiPolygon, box, LineString
from shapely.ops import unary_union, nearest_points

DATA_PATH = r"k:\Warroom\warroom\data\board_tiles.json"
DRAFT_PATH = r"k:\Warroom\neighbors_draft.md"

with open(DATA_PATH, "r", encoding="utf-8") as f:
    data = json.load(f)

by_id = {t["id"]: t for t in data["tiles"]}


def to_shape(tid):
    polys = []
    for r in by_id[tid]["polygons"]:
        if len(r) >= 3:
            p = Polygon(r)
            if not p.is_valid:
                p = p.buffer(0)
            if not p.is_empty and p.area > 1e-6:
                polys.append(p)
    return unary_union(polys)


def shape_to_rings(geom, min_area=0.002):
    if geom.is_empty:
        return []
    parts = []
    if isinstance(geom, Polygon):
        parts = [geom]
    elif isinstance(geom, MultiPolygon):
        parts = list(geom.geoms)
    else:
        parts = [g for g in getattr(geom, "geoms", []) if isinstance(g, (Polygon, MultiPolygon))]
        flat = []
        for g in parts:
            if isinstance(g, Polygon):
                flat.append(g)
            else:
                flat.extend(g.geoms)
        parts = flat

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


def set_shape(tid, geom, update_outlines=False):
    rings = shape_to_rings(geom)
    if rings:
        by_id[tid]["polygons"] = rings
        if update_outlines or by_id[tid].get("kind") == "sea":
            by_id[tid]["outlines"] = rings


# 0. Clean stray Alpine ring (Liechtenstein/Lake Constance) from M-1
m1 = to_shape("M-1")
m1 = m1.difference(box(8.5, 45.0, 12.0, 48.0))
set_shape("M-1", m1)

# 1. IMP_HT: expand to cover Wakhan Corridor / Kashmir and Arunachal (separating B18 from C3/C5 and touching N18)
imp_ht = to_shape("IMP_HT")
b18 = to_shape("B18")
c5 = to_shape("C5")
c3 = to_shape("C3")
n18 = to_shape("N18")
kashmir_wakhan = box(72.0, 34.4, 78.2, 37.5)
arunachal = box(91.5, 26.8, 98.0, 29.6)
# Take Kashmir/Wakhan & Arunachal strip from B18, plus a thin Wakhan bridge to N18
wakhan_bridge = box(73.8, 36.2, 76.2, 37.3).difference(c5.buffer(-0.02))
take_from_b18 = b18.intersection(unary_union([kashmir_wakhan, arunachal]))
imp_ht = unary_union([imp_ht, take_from_b18, wakhan_bridge]).buffer(0)
b18 = b18.difference(imp_ht.buffer(0.001))
set_shape("IMP_HT", imp_ht)
set_shape("B18", b18)

# 2. G15 coastal part (Togo/Benin) -> B14
g15 = to_shape("G15")
b14 = to_shape("B14")
g15_east = g15.intersection(box(0.8, 3.5, 5.0, 12.0))
b14 = unary_union([b14, g15_east]).buffer(0)
g15 = g15.difference(box(0.8, 3.5, 5.0, 12.0))
set_shape("B14", b14)
set_shape("G15", g15)

# 3. A-3 moves east, taking left part of A-4 until touching R3 (lon <= 32.0)
a3 = to_shape("A-3")
a4 = to_shape("A-4")
a4_west = a4.intersection(box(-30.0, 55.0, 32.0, 85.0))
a3 = unary_union([a3, a4_west]).buffer(0)
a4 = a4.difference(box(-30.0, 55.0, 32.0, 85.0))
set_shape("A-3", a3)
set_shape("A-4", a4)

# 4a. R1 moves east, taking left part of R11 (lon <= 55.5) so R1 touches R8
r1 = to_shape("R1")
r11 = to_shape("R11")
r11_west = r11.intersection(box(40.0, 48.0, 55.5, 62.0))
r1 = unary_union([r1, r11_west]).buffer(0)
r11 = r11.difference(box(40.0, 48.0, 55.5, 62.0))
set_shape("R1", r1)
set_shape("R11", r11)

# 4b. R10 moves east, taking south-west part of R13 (lon <= 91.0, lat <= 51.5) so R10 touches N19
r10 = to_shape("R10")
r13 = to_shape("R13")
r13_sw = r13.intersection(box(70.0, 46.0, 91.0, 51.5))
r10 = unary_union([r10, r13_sw]).buffer(0)
r13 = r13.difference(box(70.0, 46.0, 91.0, 51.5))
set_shape("R10", r10)
set_shape("R13", r13)

# 5. A-18 retreats north (lat >= -16.5), southern part -> A-19
a18 = to_shape("A-18")
a19 = to_shape("A-19")
a18_south = a18.intersection(box(-50.0, -50.0, 30.0, -16.5))
a19 = unary_union([a19, a18_south]).buffer(0)
a18 = a18.difference(box(-50.0, -50.0, 30.0, -16.5))
set_shape("A-18", a18)
set_shape("A-19", a19)

# 6. A-12 takes A-10 & A-11 south of N3 (lat <= 18.0) and eastern strip to A-9
a10 = to_shape("A-10")
a11 = to_shape("A-11")
a12 = to_shape("A-12")
carib_south = box(-90.0, 5.0, -55.0, 18.2)
a10_south = a10.intersection(carib_south)
a11_south = a11.intersection(box(-86.0, 5.0, -70.0, 18.2))
a12 = unary_union([a12, a10_south, a11_south]).buffer(0)
a10 = a10.difference(carib_south)
a11 = a11.difference(box(-86.0, 5.0, -70.0, 18.2))
set_shape("A-12", a12)
set_shape("A-10", a10)
set_shape("A-11", a11)

# 7. J1-J2 shortest line + R15-R16 horizontal line to P-1 rightmost lon -> P-1
j1 = to_shape("J1")
j2 = to_shape("J2")
r15 = to_shape("R15")
r16 = to_shape("R16")
p0 = to_shape("P-0")
p1 = to_shape("P-1")
p2 = to_shape("P-2")

pt_j1, pt_j2 = nearest_points(j1, j2)
# Find R15-R16 coastal junction latitude
r15_r16_shared = r15.buffer(0.05).intersection(r16.buffer(0.05))
lat_r15_16 = r15_r16_shared.bounds[3] if not r15_r16_shared.is_empty else 54.5
p1_max_lon = p1.bounds[2]  # 150.0

# Build polygon representing the transfer zone:
# East of (pt_j2 -> pt_j1), south of lat_r15_16, west of p1_max_lon
# Use a clean divider: from (pt_j2) -> (pt_j1) -> (141.8, 45.5) -> (141.8, lat_r15_16) -> (p1_max_lon, lat_r15_16) -> (p1_max_lon, 30.0) -> (pt_j1.x, 30.0)
transfer_poly = Polygon([
    (pt_j2.x, pt_j2.y),
    (pt_j1.x, pt_j1.y),
    (pt_j1.x, 30.0),
    (p1_max_lon, 30.0),
    (p1_max_lon, lat_r15_16),
    (136.0, lat_r15_16),
    (128.0, 43.0),
    (pt_j2.x, pt_j2.y),
]).buffer(0)

# Take from P-0 and P-2 (positive longitudes only so antimeridian P-2 isn't touched)
p0_take = p0.intersection(transfer_poly)
p2_take = p2.intersection(transfer_poly)
p1 = unary_union([p1, p0_take, p2_take]).buffer(0)
p0 = p0.difference(transfer_poly)
p2 = p2.difference(transfer_poly)
set_shape("P-1", p1)
set_shape("P-0", p0)
set_shape("P-2", p2)

# 8. I-2 expands east to touch B18 and I-7 (taking northern I-6 lat >= 5.5)
i2 = to_shape("I-2")
i6 = to_shape("I-6")
i6_north = i6.intersection(box(60.0, 5.5, 80.0, 15.0))
i2 = unary_union([i2, i6_north]).buffer(0)
i6 = i6.difference(box(60.0, 5.5, 80.0, 15.0))
set_shape("I-2", i2)
set_shape("I-6", i6)

# 9. M-1 right side -> M-2 (lon >= 3.5, and along Algeria coast lat <= 38.5 & lon >= -1.0)
m1 = to_shape("M-1")
m2 = to_shape("M-2")
m1_east = unary_union([
    box(3.5, 30.0, 15.0, 46.0),
    box(-1.0, 30.0, 3.5, 38.5),
])
m1_take = m1.intersection(m1_east)
m2 = unary_union([m2, m1_take]).buffer(0)
m1 = m1.difference(m1_east)
set_shape("M-1", m1)
set_shape("M-2", m2)

# 10. A-15 / A-16 boundary moves south to middle of G11 west coast (lat = 31.5)
a15 = to_shape("A-15")
a16 = to_shape("A-16")
a16_north = a16.intersection(box(-25.0, 31.5, 0.0, 40.0))
a15 = unary_union([a15, a16_north]).buffer(0)
a16 = a16.difference(box(-25.0, 31.5, 0.0, 40.0))
set_shape("A-15", a15)
set_shape("A-16", a16)

# Sync neighbors from neighbors_draft.md
with open(DRAFT_PATH, "r", encoding="utf-8") as f:
    for line in f:
        if not line.startswith("| `"):
            continue
        parts = [p.strip() for p in line.split("|")]
        tid = re.match(r"^`([^`]+)`", parts[1]).group(1)
        nbs = re.findall(r"`([^`]+)`", parts[4])
        if tid in by_id:
            by_id[tid]["neighbors"] = nbs

with open(DATA_PATH, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)

print("Applied all 10 boundary rules + synced neighbors!")
print(f"J1-J2 shortest: ({pt_j1.x:.2f},{pt_j1.y:.2f}) <-> ({pt_j2.x:.2f},{pt_j2.y:.2f}), R15-R16 lat={lat_r15_16:.2f}, P1 max_lon={p1_max_lon:.2f}")
