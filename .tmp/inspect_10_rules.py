import json
from shapely.geometry import Polygon, MultiPolygon
from shapely.ops import unary_union

bt = json.load(open(r"k:\Warroom\warroom\data\board_tiles.json", encoding="utf-8"))
by_id = {t["id"]: t for t in bt["tiles"]}

def to_shape(tid):
    polys = []
    for r in by_id[tid]["polygons"]:
        if len(r) >= 3:
            p = Polygon(r)
            if not p.is_valid:
                p = p.buffer(0)
            if not p.is_empty:
                polys.append(p)
    return unary_union(polys)

def info(tid):
    s = to_shape(tid)
    print(f"{tid:6s} bounds={tuple(round(x,2) for x in s.bounds)}")

for group, ids in [
    ("IMP_HT/B18/N18/C3/C5", ["IMP_HT", "B18", "N18", "C3", "C5"]),
    ("West Africa", ["B14", "G15", "B13"]),
    ("Norway/Barents", ["A-3", "A-4", "R3", "G10", "G9"]),
    ("USSR", ["R1", "R11", "R8", "R10", "R13", "N19"]),
    ("South Atlantic", ["A-18", "A-19", "B10", "N16"]),
    ("Caribbean", ["A-10", "A-11", "A-12", "N3", "N2", "N4"]),
    ("Japan/Korea/Okhotsk", ["J1", "J2", "J19", "R15", "R16", "P-0", "P-1", "P-2"]),
    ("Indian Ocean", ["I-1", "I-2", "I-6", "I-7", "B18"]),
    ("Mediterranean", ["M-1", "M-2", "G11", "G12", "G13"]),
    ("Morocco/Iberia", ["A-15", "A-16", "G11"]),
]:
    print("===", group)
    for tid in ids:
        info(tid)
