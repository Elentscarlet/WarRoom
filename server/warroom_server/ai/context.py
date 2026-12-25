"""Build a compact public board without copying transport or order fields."""

from collections import Counter
from dataclasses import asdict
from functools import lru_cache

from ..game.economy import _production
from ..scenarios import get_data_dir, _read_config


@lru_cache(maxsize=2)
def _tile_names(path):
    return {tile["id"]: tile.get("name_zh") or tile["name"]
            for tile in _read_config(path)["tiles"]}


def previous_round(view, cid, board):
    number = view["round_number"] - 1
    if not number:
        return {}
    results = {}
    for move in view["previous_operations"]:
        target = move.get("target")
        if isinstance(target, str) and target in board:
            results.setdefault(target, []).append(move.get("result"))
    for battle in view["battle_reports"]:
        target = battle.get("tile_id")
        if battle.get("round") != number or target not in board or cid not in battle.get("participants", []):
            continue
        results.setdefault(target, []).append(
            "captured" if battle.get("captured_by") == cid else
            "lost" if battle.get("captured_by") else "no_change")
    return {
        "round": number,
        "targets": list(results),
        "results": results,
        "unresolved": [tid for tid in results if board[tid].get("conflict") or board[tid]["owner"] != cid],
    }


def static_map(state):
    tiles = state.tiles
    names = _tile_names(get_data_dir() / "board_tiles.json")
    result = {}
    for tid, tile in sorted(tiles.items()):
        if tile.is_impassable:
            continue
        info = {"name": names.get(tid, tid)}
        if tile.is_sea:
            info["sea"] = True
        if tile.is_capital:
            info["capital"] = True
        if tile.victory_points:
            info["vp"] = tile.victory_points
        info["neighbors"] = sorted(n for n in tile.neighbor_ids if n in tiles and not tiles[n].is_impassable)
        if not tile.is_sea:
            if tid in state.railways:
                rail = sorted(t for t in state.railways[tid] if t in tiles)
                if rail:
                    info["rail"] = rail
            ports = [p.sea_tile for p in tile.ports if p.sea_tile in tiles]
            if ports:
                info["ports"] = ports
            base = {k: v for k, v in asdict(tile.base_production).items() if v}
            if base:
                info["base_income"] = base
        result[tid] = info
    return result


def format_static_map(smap):
    lines = []
    for tid, info in smap.items():
        parts = [f"{tid} {info['name']}"]
        if info.get("sea"):
            parts.append("海")
        if info.get("capital"):
            parts.append("首都")
        if info.get("vp"):
            parts.append(f"vp{info['vp']}")
        if info.get("neighbors"):
            parts.append("邻:" + ",".join(info["neighbors"]))
        if info.get("rail"):
            parts.append("铁:" + ",".join(info["rail"]))
        if info.get("ports"):
            parts.append("港:" + ",".join(info["ports"]))
        if info.get("base_income"):
            parts.append("产:" + ",".join(f"{k}{v}" for k, v in info["base_income"].items()))
        lines.append(" | ".join(parts))
    return "\n".join(lines)


def summarize(view, state, cid):
    tiles = state.tiles
    countries = view["countries"]
    owners = {tid: key for key, c in countries.items() for tid in c["tile_ids"]}
    units = {}
    totals = {key: Counter() for key in countries}
    stationed = {}
    for key, unit in view["units"].items():
        if not sum(unit["strength"].values()):
            continue
        units[key] = {"tile": unit["tile_id"], "s": unit["strength"]}
        owner, tid = unit["country_id"], unit["tile_id"]
        totals[owner].update(unit["strength"])
        stationed.setdefault(tid, {}).setdefault(owner, Counter())[unit["unit_type"]] += sum(unit["strength"].values())
    board = {}
    for tid, tile in sorted(tiles.items()):
        if tile.is_impassable:
            continue
        info = {"owner": owners.get(tid)}
        if tid in view["conflict_tiles"]:
            info["conflict"] = True
        if tid in stationed:
            info["stationed"] = {k: dict(v) for k, v in stationed[tid].items()}
        if not tile.is_sea:
            if tile.can_produce_units:
                info["factory_limit"] = tile.production_unit_limit
            if tile.bomb_tokens:
                info["bombs"] = tile.bomb_tokens
            if tid in state.railways and not tile.railway_usable:
                info["rail_disabled"] = True
            ports = [p.sea_tile for p in tile.ports if p.sea_tile in tiles]
            if ports and not tile.port_usable:
                info["port_disabled"] = True
            if owners.get(tid):
                income = _production(tile, state.countries, strict=False)
                if income != tile.base_production:
                    info["reduced_income"] = {k: v for k, v in asdict(income).items() if v}
            elif not tile.neutral_invaded and tile.neutral_garrison:
                info["neutral_garrison"] = dict(tile.neutral_garrison)
        board[tid] = info
    fields = ("stockpile", "expected_income", "status", "stress", "pressure_limit",
              "medals", "max_planning_orders", "command_tokens")
    return {
        "scenario": view["scenario_id"], "round": view["round_number"], "phase": view["phase"],
        "country": cid, "nations": {k: {f: c[f] for f in fields} for k, c in countries.items()},
        "on_map_totals": {k: dict(v) for k, v in totals.items()},
        "board": board, "units": units, "under_construction": view["pending_deployments"].get(cid, {}),
        "previous": previous_round(view, cid, board),
    }
