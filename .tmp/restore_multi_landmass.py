import json

cur_path = r"k:\Warroom\warroom\data\board_tiles.json"
old_path = r"k:\Warroom\.analysis\board_tiles.before-ref-adjust.json"
with open(cur_path, "r", encoding="utf-8") as f:
    cur = json.load(f)
with open(old_path, "r", encoding="utf-8") as f:
    old = json.load(f)

c_map = {t["id"]: t for t in cur["tiles"]}
o_map = {t["id"]: t for t in old["tiles"]}


def area(r):
    return abs(sum(r[i][0] * r[(i + 1) % len(r)][1] - r[(i + 1) % len(r)][0] * r[i][1] for i in range(len(r)))) * 0.5


for tid in ["B1", "N14", "J1", "J10", "J14", "N3"]:
    old_rings = sorted([r for r in o_map[tid]["polygons"] if len(r) >= 3], key=area, reverse=True)
    extra = [r for r in old_rings[1:] if area(r) >= 0.3]
    c_map[tid]["polygons"] = [c_map[tid]["polygons"][0]] + extra
    areas = [round(area(r), 2) for r in c_map[tid]["polygons"]]
    print(f"{tid:4s}: 1 -> {len(c_map[tid]['polygons'])} rings (areas={areas})")

with open(cur_path, "w", encoding="utf-8") as f:
    json.dump(cur, f, ensure_ascii=False, indent=2)
