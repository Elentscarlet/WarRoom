from collections.abc import Mapping
from dataclasses import replace
from random import choice

from .economy import _production as _tile_production
from .models import (
    Country,
    CountryStatus,
    Resources,
    Tile,
    Unit,
    UnitType,
    available_command_tokens,
    command_token_limit,
)
from .movement import AXIS_COUNTRIES, are_enemies, valid_sub_retreat_tiles

DICE_FACES: tuple[str, ...] = (
    "yellow", "yellow", "yellow", "yellow",
    "blue", "blue", "blue",
    "green", "green",
    "red",
    "white",
    "black",
)
COLORS: tuple[str, ...] = ("yellow", "blue", "green", "red", "black", "white")
MAX_DICE_PER_STAGE = 30
DICE_BATCH_SIZE = 10

LAND_SLOTS: tuple[dict, ...] = (
    {"troop": "bmr", "stance": "战略轰炸", "air": 1, "surface": 4, "surface_label": "轰炸", "hp": 2},
    {"troop": "bmr", "stance": "空地支援", "air": 1, "surface": 4, "surface_label": "对地", "hp": 2},
    {"troop": "ftr", "stance": "制空", "air": 3, "surface": 0, "surface_label": "对地", "hp": 2},
    {"troop": "ftr", "stance": "对地", "air": 0, "surface": 3, "surface_label": "对地", "hp": 2},
    {"troop": "arm", "stance": "防御", "air": 1, "surface": 2, "surface_label": "对地", "hp": 3},
    {"troop": "arm", "stance": "进攻", "air": 0, "surface": 4, "surface_label": "对地", "hp": 2},
    {"troop": "art", "stance": "防空", "air": 2, "surface": 1, "surface_label": "对地", "hp": 2},
    {"troop": "art", "stance": "对地", "air": 0, "surface": 2, "surface_label": "对地", "hp": 2},
    {"troop": "inf", "stance": "防御", "air": 0, "surface": 1, "surface_label": "对地", "hp": 2},
    {"troop": "inf", "stance": "进攻", "air": 0, "surface": 2, "surface_label": "对地", "hp": 1},
)

OCEAN_SLOTS: tuple[dict, ...] = (
    {"troop": "bmr", "stance": "对海轰炸", "air": 1, "surface": 3, "surface_label": "对海", "hp": 2},
    {"troop": "ftr", "stance": "制空", "air": 3, "surface": 0, "surface_label": "对海", "hp": 2},
    {"troop": "ftr", "stance": "对海", "air": 0, "surface": 3, "surface_label": "对海", "hp": 2},
    {"troop": "BB", "stance": "防空", "air": 2, "surface": 3, "surface_label": "对海", "hp": 3},
    {"troop": "BB", "stance": "进攻", "air": 1, "surface": 4, "surface_label": "对海", "hp": 3},
    {"troop": "CV", "stance": "防空", "air": 2, "surface": 1, "surface_label": "对海", "hp": 3},
    {"troop": "CV", "stance": "进攻", "air": 1, "surface": 2, "surface_label": "对海", "hp": 3},
    {"troop": "CR", "stance": "护航", "air": 2, "surface": 2, "surface_label": "对海", "hp": 2},
    {"troop": "CR", "stance": "进攻", "air": 1, "surface": 3, "surface_label": "对海", "hp": 2},
    {"troop": "SS", "stance": "潜航", "air": 0, "surface": 2, "surface_label": "对海", "hp": 2},
)

_SLOT_STATS: dict[tuple[bool, str, str], dict] = {}
for _sd in LAND_SLOTS:
    _SLOT_STATS[(False, _sd["troop"], _sd["stance"])] = _sd
for _sd in OCEAN_SLOTS:
    _SLOT_STATS[(True, _sd["troop"], _sd["stance"])] = _sd


def _default_slot(is_sea: bool, troop: str) -> dict | None:
    slots = OCEAN_SLOTS if is_sea else LAND_SLOTS
    for sd in slots:
        if sd["troop"] == troop:
            return sd
    return None


def _side_of(country_id: str) -> str:
    return "axis" if country_id in AXIS_COUNTRIES else "allies"


def roll_d12_batch(count: int) -> dict[str, int]:
    counts = {c: 0 for c in COLORS}
    for _ in range(max(0, count)):
        counts[choice(DICE_FACES)] += 1
    return counts


def _tokens_by_side(session: dict) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {"axis": [], "allies": []}
    for tok in session.get("tokens", []):
        out[_side_of(tok["country_id"])].append(tok)
    return out


def _has_air_units(by_side: dict[str, list[dict]]) -> bool:
    return any(
        int(tok["hp"]) > 0 and not tok.get("escaped", False) and tok["troop"] in ("bmr", "ftr")
        for side in ("axis", "allies")
        for tok in by_side[side]
    )


def _has_surface_combat(by_side: dict[str, list[dict]], is_sea: bool) -> bool:
    target_troops = {"BB", "CV", "CR", "SS"} if is_sea else {"arm", "art", "inf"}
    ax_targets = any(
        int(tok["hp"]) > 0 and not tok.get("escaped", False) and tok["troop"] in target_troops
        for tok in by_side["axis"]
    )
    al_targets = any(
        int(tok["hp"]) > 0 and not tok.get("escaped", False) and tok["troop"] in target_troops
        for tok in by_side["allies"]
    )
    ax_pow = _compute_stage_power(by_side["axis"], "surface", is_sea)
    al_pow = _compute_stage_power(by_side["allies"], "surface", is_sea)
    return (ax_targets and al_pow > 0) or (al_targets and ax_pow > 0)


def _next_combat_stage(after_stage: str, by_side: dict[str, list[dict]], is_sea: bool) -> str:
    if after_stage == "setup" and _has_air_units(by_side):
        return "air"
    if after_stage in ("setup", "air"):
        ax_b = _compute_stage_power(by_side["axis"], "bombing", is_sea)
        al_b = _compute_stage_power(by_side["allies"], "bombing", is_sea)
        if ax_b > 0 or al_b > 0:
            return "bombing"
    if after_stage in ("setup", "air", "bombing") and _has_surface_combat(by_side, is_sea):
        return "surface"
    return "done"


def _compute_force_advantage(by_side: dict[str, list[dict]], is_sea: bool) -> str:
    adv_troops = {"BB", "CV", "CR", "SS"} if is_sea else {"arm", "art", "inf"}
    counts = {}
    for side in ("axis", "allies"):
        seen = {
            tok["troop"]
            for tok in by_side[side]
            if tok["hp"] > 0 and not tok.get("escaped", False) and tok["troop"] in adv_troops
        }
        counts[side] = len(seen)
    if counts["axis"] > counts["allies"]:
        return "axis"
    if counts["allies"] > counts["axis"]:
        return "allies"
    return ""


def _compute_stage_power(tokens: list[dict], stage: str, is_sea: bool) -> int:
    total = 0
    for tok in tokens:
        if tok["hp"] <= 0 or tok.get("escaped", False):
            continue
        sd = _SLOT_STATS.get((is_sea, tok["troop"], tok["stance"]), {})
        if stage == "air":
            total += int(sd.get("air", 0))
        elif stage == "bombing":
            if sd.get("surface_label") == "轰炸":
                total += int(sd.get("surface", 0))
        elif stage == "surface":
            if sd.get("surface_label") != "轰炸":
                total += int(sd.get("surface", 0))
    return total if stage == "bombing" else min(MAX_DICE_PER_STAGE, total)


def _has_port_support(
    sea_tile_id: str, side: str, countries: Mapping[str, Country], tiles: Mapping[str, Tile]
) -> bool:
    for cid, country in countries.items():
        if _side_of(cid) != side:
            continue
        if country.status not in (CountryStatus.START, CountryStatus.LABOR_AND_CIVIL_UNREST):
            continue
        for tid in country.tile_ids:
            t = tiles.get(tid)
            if t is not None and t.port_usable and any(p.sea_tile == sea_tile_id for p in t.ports):
                return True
    return False


def _has_escortable_capital(side_tokens: list[dict], color: str, stage: str = "surface") -> bool:
    if stage != "surface":
        return False
    for tok in side_tokens:
        if int(tok["hp"]) <= 0 or tok.get("escaped", False):
            continue
        tr = tok["troop"]
        if tr not in ("CV", "BB"):
            continue
        if color == "green" and tr == "CV":
            return True
        if color == "red" and tr == "BB":
            return True
        if color == "black":
            return True
        if color == "white" and int(tok["hp"]) == 1:
            return True
    return False


def _has_alive_cr_escort(side_tokens: list[dict]) -> bool:
    return any(
        int(t["hp"]) > 0 and not t.get("escaped", False) and t["troop"] == "CR" and t["stance"] == "护航"
        for t in side_tokens
    )


def _can_hit_token(color: str, tok: dict, stage: str, allow_escort: bool = False) -> bool:
    hp = int(tok["hp"])
    if hp <= 0 or tok.get("escaped", False):
        return False
    troop = tok["troop"]
    if stage == "air" and troop not in ("bmr", "ftr"):
        return False
    if stage != "air" and troop in ("bmr", "ftr"):
        return False
    if allow_escort and stage == "surface" and troop == "CR" and tok["stance"] == "护航" and color in ("green", "red", "black", "white"):
        return True
    if color == "yellow":
        return troop in ("inf", "SS")
    if color == "blue":
        return troop in ("art", "CR")
    if color == "green":
        return troop in ("arm", "CV", "ftr")
    if color == "red":
        return troop in ("bmr", "BB")
    if color == "white":
        return hp == 1 and troop != "SS" and not (troop == "inf" and tok.get("stance") == "进攻")
    if color == "black":
        return True
    return False


def _filter_allocatable_hits(
    raw_hits: dict[str, int], defender_tokens: list[dict], stage: str, miss_bw: bool
) -> dict[str, int]:
    if stage == "bombing":
        return {}
    effective: dict[str, int] = {}
    for c in COLORS:
        cnt = int(raw_hits.get(c, 0))
        if cnt <= 0:
            continue
        if miss_bw and c in ("white", "black"):
            continue
        allow_escort = _has_escortable_capital(defender_tokens, c, stage)
        if c == "white":
            # White dice may become valid after earlier colors (e.g. black) damage a multi-HP unit to 1 HP.
            has_potential_white_target = any(
                int(tok["hp"]) > 0
                and not tok.get("escaped", False)
                and ((stage == "air" and tok["troop"] in ("bmr", "ftr")) or (stage != "air" and tok["troop"] not in ("bmr", "ftr")))
                and tok["troop"] != "SS"
                and not (tok["troop"] == "inf" and tok.get("stance") == "进攻")
                for tok in defender_tokens
            )
            if has_potential_white_target:
                effective[c] = cnt
        elif any(_can_hit_token(c, tok, stage, allow_escort) for tok in defender_tokens):
            effective[c] = cnt
    return effective


def _pick_lowest_hp_token(tokens: list[dict], color: str, stage: str, allow_escort: bool = False) -> dict | None:
    best: dict | None = None
    best_hp = 999
    for tok in tokens:
        hp = int(tok["hp"])
        if hp <= 0 or tok.get("escaped", False):
            continue
        if not _can_hit_token(color, tok, stage, allow_escort):
            continue
        if hp < best_hp:
            best_hp = hp
            best = tok
    return best


def _auto_allocate_hits(raw_hits: dict[str, int], side_tokens: list[dict], stage: str) -> tuple[dict[str, int], int]:
    hits = dict(raw_hits)
    if stage == "bombing":
        return {}, 0
    auto_applied = 0
    changed = True
    while changed:
        changed = False
        for c in COLORS:
            while hits.get(c, 0) > 0:
                allow_escort = _has_escortable_capital(side_tokens, c, stage)
                valid_toks = [
                    tok for tok in side_tokens
                    if int(tok["hp"]) > 0 and not tok.get("escaped", False) and _can_hit_token(c, tok, stage, allow_escort)
                ]
                if not valid_toks:
                    hits.pop(c, None)
                    changed = True
                    break
                slot_keys = {(tok["troop"], tok["stance"]) for tok in valid_toks}
                if len(slot_keys) == 1:
                    min_hp = min(int(tok["hp"]) for tok in valid_toks)
                    min_hp_toks = [tok for tok in valid_toks if int(tok["hp"]) == min_hp]
                    distinct_countries = {tok["country_id"] for tok in min_hp_toks}
                    if len(distinct_countries) > 1:
                        return hits, auto_applied
                    target = min_hp_toks[0]
                    target["hp"] = max(0, int(target["hp"]) - 1)
                    hits[c] -= 1
                    if hits[c] <= 0:
                        hits.pop(c, None)
                    auto_applied += 1
                    changed = True
                else:
                    return hits, auto_applied
    return hits, auto_applied


def _flee_damaged_submarines(side_tokens: list[dict]) -> int:
    fled = 0
    for tok in side_tokens:
        if tok["troop"] == "SS" and int(tok["hp"]) == 1 and not tok.get("escaped", False):
            tok["escaped"] = True
            fled += 1
    return fled


def open_combat_session(
    tile_id: str,
    tile: Tile,
    units: Mapping[tuple[str, str], Unit],
    turn_order: tuple[str | None, ...] = (),
) -> dict:
    tokens: list[dict] = []
    participants: list[str] = []
    for (cid, uid), unit in sorted(units.items()):
        if unit.tile_id != tile_id or unit.dived or sum(unit.strength.values()) <= 0:
            continue
        if tile.is_sea and unit.unit_type == UnitType.ARMY:
            continue
        if cid not in participants:
            participants.append(cid)
        for troop, cnt in unit.strength.items():
            sd = _default_slot(tile.is_sea, troop)
            if sd is None:
                continue
            for _ in range(int(cnt)):
                tokens.append({
                    "token_id": f"t{len(tokens)}",
                    "country_id": cid,
                    "unit_id": uid,
                    "troop": troop,
                    "stance": sd["stance"],
                    "hp": int(sd["hp"]),
                    "max_hp": int(sd["hp"]),
                    "escaped": False,
                })
    first_side = "axis"
    for tc in turn_order:
        if tc and tc in participants:
            first_side = _side_of(tc)
            break
    else:
        for tc in turn_order:
            if tc:
                side_tc = _side_of(tc)
                if any(_side_of(p) == side_tc for p in participants):
                    first_side = side_tc
                    break
    return {
        "tile_id": tile_id,
        "is_sea": tile.is_sea,
        "participants": participants,
        "confirmed_countries": [],
        "first_side": first_side,
        "roll_confirmations": [],
        "stage": "setup",
        "rolled": False,
        "raw_rolls": {},
        "roll_batches": [],
        "pending_hits": {"axis": {}, "allies": {}},
        "pending_bombing_black": {"axis": 0, "allies": 0},
        "pending_escort_target": None,
        "repair_confirmations": [],
        "remaining_dice": {"axis": 0, "allies": 0},
        "batch_index": 0,
        "active_batch_side": "",
        "surface_advantage": None,
        "bombing_losses_so_far": {"oil": 0, "iron": 0, "osr": 0},
        "garrison_event": None,
        "note": "",
        "tokens": tokens,
    }


def set_combat_stances(session: dict, country_id: str, updates: list[dict]) -> dict:
    if session["stage"] != "setup":
        raise ValueError("Stances can only be changed during setup.")
    if country_id in session["confirmed_countries"]:
        raise ValueError("Cancel confirmation before changing stances.")
    is_sea = bool(session["is_sea"])
    next_session = dict(session)
    tokens = [dict(t) for t in session["tokens"]]

    # Apply requested stance counts or per-token updates
    # updates: [{"troop": "inf", "from_stance": "...", "to_stance": "...", "count": 1}]
    for upd in updates:
        troop = str(upd.get("troop", ""))
        to_stance = str(upd.get("to_stance", ""))
        from_stance = upd.get("from_stance")
        count = int(upd.get("count", 1))
        sd = _SLOT_STATS.get((is_sea, troop, to_stance))
        if sd is None:
            raise ValueError(f"Invalid stance {to_stance!r} for {troop!r}.")
        moved = 0
        for tok in tokens:
            if tok["country_id"] != country_id or tok["troop"] != troop:
                continue
            if from_stance is not None and tok["stance"] != from_stance:
                continue
            if tok["stance"] == to_stance:
                continue
            tok["stance"] = to_stance
            tok["max_hp"] = int(sd["hp"])
            tok["hp"] = int(sd["hp"])
            moved += 1
            if moved >= count:
                break

    next_session["tokens"] = tokens
    return next_session


def _confirmed_side_counts(confirmed_countries: list[str], participants: list[str]) -> tuple[int, int]:
    required_sides = {_side_of(cid) for cid in participants}
    confirmed_sides = {_side_of(cid) for cid in confirmed_countries if cid in participants}
    return len(confirmed_sides & required_sides), len(required_sides)


def _all_sides_confirmed(confirmed_countries: list[str], participants: list[str]) -> bool:
    done, total = _confirmed_side_counts(confirmed_countries, participants)
    return total > 0 and done >= total


def confirm_combat_session(
    session: dict,
    country_id: str,
    confirmed: bool,
    countries: Mapping[str, Country] | None = None,
    tiles: Mapping[str, Tile] | None = None,
) -> dict:
    if country_id not in session["participants"]:
        raise ValueError(f"{country_id} is not a participant in this battle.")
    next_session = dict(session)
    next_session["tokens"] = [dict(t) for t in session["tokens"]]
    conf = list(session["confirmed_countries"])
    if confirmed and country_id not in conf:
        conf.append(country_id)
    elif not confirmed and country_id in conf:
        conf.remove(country_id)
    next_session["confirmed_countries"] = conf

    if next_session["stage"] == "setup" and _all_sides_confirmed(conf, next_session["participants"]):
        by_side = _tokens_by_side(next_session)
        has_ax = len(by_side["axis"]) > 0
        has_al = len(by_side["allies"]) > 0
        ax_b = _compute_stage_power(by_side["axis"], "bombing", next_session["is_sea"])
        al_b = _compute_stage_power(by_side["allies"], "bombing", next_session["is_sea"])
        if next_session["is_sea"] and (not has_ax or not has_al):
            next_session["stage"] = "bombing" if (ax_b > 0 or al_b > 0) else "done"
            next_session["rolled"] = False
        elif not next_session["is_sea"] and (not has_ax or not has_al):
            inv_side = "axis" if has_ax else "allies"
            has_land_inv = any(t["troop"] in ("inf", "art", "arm") and t["hp"] > 0 for t in by_side[inv_side])
            g_note = ""
            if has_land_inv:
                g_roll = roll_d12_batch(2)
                blacks = g_roll.get("black", 0)
                hit_troop = ""
                for c, tr in (("yellow", "inf"), ("blue", "art"), ("green", "arm")):
                    if g_roll.get(c, 0) + blacks >= 2:
                        for tok in by_side[inv_side]:
                            if tok["troop"] == tr and tok["hp"] > 0:
                                tok["hp"] = 0
                                hit_troop = tr
                                break
                        if hit_troop:
                            break
                if not hit_troop and blacks >= 2:
                    for tok in by_side[inv_side]:
                        if tok["troop"] in ("inf", "art", "arm") and tok["hp"] > 0:
                            tok["hp"] = 0
                            hit_troop = tok["troop"]
                            break
                roll_txt = " ".join(
                    f"{lbl}{g_roll[c]}"
                    for c, lbl in (("yellow", "黄"), ("blue", "蓝"), ("green", "绿"), ("red", "红"), ("black", "黑"), ("white", "白"))
                    if g_roll.get(c, 0) > 0
                )
                next_session["raw_rolls"] = {
                    "axis": g_roll if inv_side == "allies" else {},
                    "allies": g_roll if inv_side == "axis" else {},
                }
                g_note = f"驻防掷2骰[{roll_txt}]: 击毁1个{hit_troop}" if hit_troop else f"驻防掷2骰[{roll_txt}]: 未命中"
                next_session["garrison_event"] = {
                    "roll": dict(g_roll),
                    "hit_troop": hit_troop,
                    "note": g_note,
                }
            if ax_b > 0 or al_b > 0:
                next_session["stage"] = "bombing"
                next_session["rolled"] = False
                next_session["note"] = g_note
            else:
                next_session["stage"] = "done"
                next_session["rolled"] = has_land_inv
                next_session["note"] = g_note or "无轰炸或地面交战兵力，战斗结束"
                _apply_post_combat_auto_repairs(next_session, countries or {}, tiles or {})
        else:
            next_stage = _next_combat_stage("setup", by_side, bool(next_session["is_sea"]))
            next_session["stage"] = next_stage
            next_session["rolled"] = False
            if next_stage == "surface":
                next_session["surface_advantage"] = _compute_force_advantage(
                    by_side, bool(next_session["is_sea"])
                )
            elif next_stage == "done":
                _apply_post_combat_auto_repairs(next_session, countries or {}, tiles or {})
    return next_session


def _apply_bomb_token(tile: Tile) -> Tile:
    if tile.is_sea:
        return tile
    if tile.can_produce_units:
        return replace(
            tile,
            bomb_tokens=tile.bomb_tokens + 1,
            railway_usable=False,
            port_usable=False,
            production_unit_limit=max(0, tile.production_unit_limit - 1),
        )
    return replace(
        tile,
        bomb_tokens=max(1, tile.bomb_tokens),
        railway_usable=False,
        port_usable=False,
    )


# Strategic raids (p. 17). Convoy raids are resolved separately.
_BOMB_TROOPS = {
    "yellow": ("inf", "SS"), "blue": ("art", "CR"),
    "green": ("arm", "CV", "ftr"), "red": ("bmr", "BB"),
}
_BOMB_RESOURCES = {"yellow": "osr", "blue": "iron", "red": "oil"}


def _bomb_targets(session, side, color, countries, tiles, deps):
    tid = session["tile_id"]
    tile = tiles[tid]
    options = []
    if color in ("white", "black") and not tile.is_sea:
        options.append(["infrastructure", ""])
    owner = next((cid for cid, c in countries.items() if tid in c.tile_ids), None)
    if owner and _side_of(owner) != side and color != "white":
        cap = _tile_production(tile, countries, strict=False)
        used = session.get("bombing_losses_so_far", {})
        for face, key in _BOMB_RESOURCES.items():
            if color in (face, "black") and getattr(cap, key) > used.get(key, 0) and getattr(countries[owner].stockpile, key) > 0:
                options.append(["resource", key])
    for face, troops in _BOMB_TROOPS.items():
        if color in (face, "black"):
            for troop in troops:
                if any(_side_of(cid) != side and sites.get(tid, {}).get(troop, 0) > 0
                       for cid, sites in deps.items()):
                    options.append(["deployment", troop])
    return options


def _resolve_bomb_dice(session, side, dice, countries, tiles, deps, choice=None):
    """Apply at most one confirmed die, then offer the next die with refreshed targets."""
    tid = session["tile_id"]
    results = list(session.get("bomb_results", []))
    session.pop("pending_bombing", None)
    for index, color in enumerate(dice):
        options = _bomb_targets(session, side, color, countries, tiles, deps) or [["miss", ""]]
        if choice is not None:
            if choice not in options:
                raise ValueError("该目标不能分配给当前轰炸骰。")
            kind, key = choice
            choice = None
        else:
            session["pending_bombing"] = {
                "side": side, "color": color, "options": options, "dice": dice[index:],
                "die_id": f"{session['batch_index']}-{len(results) + 1}",
            }
            break

        if kind == "miss":
            results.append("未命中")
        elif kind == "infrastructure":
            tiles[tid] = _apply_bomb_token(tiles[tid])
            results.append("设施受损")
        elif kind == "resource":
            owner = next(cid for cid, c in countries.items() if tid in c.tile_ids)
            c = countries[owner]
            countries[owner] = replace(c, stockpile=replace(c.stockpile, **{key: getattr(c.stockpile, key) - 1}))
            used = dict(session.get("bombing_losses_so_far", {}))
            used[key] = used.get(key, 0) + 1
            session["bombing_losses_so_far"] = used
            results.append({"oil": "油", "iron": "钢", "osr": "民"}[key] + "-1")
        else:
            cid = next(cid for cid, sites in deps.items()
                       if _side_of(cid) != side and sites.get(tid, {}).get(key, 0) > 0)
            troops = deps[cid][tid]
            troops[key] -= 1
            if not troops[key]:
                del troops[key]
            if not troops:
                del deps[cid][tid]
            if not deps[cid]:
                del deps[cid]
            losses = dict(session.get("bomb_casualties", {}))
            row = dict(losses.get(cid, {}))
            row[key] = row.get(key, 0) + 1
            losses[cid] = row
            session["bomb_casualties"] = losses
            results.append(f"在建{key}-1")

    pending = session.get("pending_bombing", {})
    session["pending_bombing_black"] = {
        s: pending.get("dice", []).count("black") if s == side else 0 for s in ("axis", "allies")
    }
    session["bomb_results"] = results
    summary = " ".join(results)
    if pending:
        summary += f"  第 {len(results) + 1}/{len(results) + len(pending['dice'])} 骰"
    session["note"] = f"第{session.get('batch_index', 1)}批轰炸 · {summary}"


def _pick_next_batch_side(
    rem_dice: Mapping[str, int], prev_side: str, first_side: str
) -> str:
    if not prev_side:
        other = first_side or "axis"
        fallback = "allies" if other == "axis" else "axis"
    else:
        other = "allies" if prev_side == "axis" else "axis"
        fallback = prev_side
    if int(rem_dice.get(other, 0)) > 0:
        return other
    if int(rem_dice.get(fallback, 0)) > 0:
        return fallback
    return ""


def _apply_post_combat_auto_repairs(
    session: dict, countries: Mapping[str, Country], tiles: Mapping[str, Tile]
) -> None:
    if session.get("stage") != "done":
        return
    is_sea = bool(session.get("is_sea", False))
    tile_id = str(session.get("tile_id", ""))
    port_cache: dict[str, bool] = {}
    for tok in session.get("tokens", []):
        if tok.get("escaped", False):
            continue
        hp = int(tok["hp"])
        max_hp = int(tok["max_hp"])
        if hp <= 0 or hp >= max_hp:
            continue
        if tok["troop"] == "SS" and hp == 1:
            tok["escaped"] = True
            continue
        if hp == 2 and max_hp == 3:
            tok["hp"] = max_hp
            continue
        if is_sea and tok["troop"] in ("BB", "CV", "CR", "SS"):
            side = _side_of(tok["country_id"])
            if side not in port_cache:
                port_cache[side] = _has_port_support(tile_id, side, countries, tiles)
            if port_cache[side]:
                tok["hp"] = max_hp


def _resolve_stage_dice_batch(
    next_session: dict,
    by_side: dict[str, list[dict]],
    stage: str,
    is_sea: bool,
    tile_id: str,
    ax_batch: int,
    al_batch: int,
    next_countries: dict[str, Country],
    next_tiles: dict[str, Tile],
    next_deps: dict[str, dict[str, dict[str, int]]] | None = None,
) -> None:
    adv = next_session.get("surface_advantage")
    if adv is None:
        adv = _compute_force_advantage(by_side, is_sea) if stage == "surface" else ""
        if stage == "surface":
            next_session["surface_advantage"] = adv
    ax_raw = roll_d12_batch(ax_batch) if ax_batch > 0 else {}
    al_raw = roll_d12_batch(al_batch) if al_batch > 0 else {}
    b_idx = int(next_session.get("batch_index", 1))
    rem = next_session.get("remaining_dice", {"axis": 0, "allies": 0})
    rem_ax = int(rem.get("axis", 0))
    rem_al = int(rem.get("allies", 0))
    batches = list(next_session.get("roll_batches", []))
    batches.append({"batch": b_idx, "axis": dict(ax_raw), "allies": dict(al_raw)})
    next_session["roll_batches"] = batches

    if stage == "bombing":
        # Each batch belongs to exactly one bomber, even above 30 total dice.
        side, raw = ("axis", ax_raw) if ax_batch else ("allies", al_raw)
        next_session["rolled"] = True
        next_session["raw_rolls"] = {"axis": ax_raw, "allies": al_raw}
        next_session["pending_hits"] = {"axis": {}, "allies": {}}
        next_session["bomb_results"] = []
        dice = [color for color in ("white", *_BOMB_TROOPS, "black") for _ in range(raw.get(color, 0))]
        _resolve_bomb_dice(next_session, side, dice, next_countries, next_tiles,
                           next_deps if next_deps is not None else {})
        return

    ax_eff = _filter_allocatable_hits(ax_raw, by_side["allies"], stage, stage == "surface" and adv == "allies")
    al_eff = _filter_allocatable_hits(al_raw, by_side["axis"], stage, stage == "surface" and adv == "axis")
    rem_al_hits, _ = _auto_allocate_hits(ax_eff, by_side["allies"], stage)
    rem_ax_hits, _ = _auto_allocate_hits(al_eff, by_side["axis"], stage)
    if not rem_al_hits:
        _flee_damaged_submarines(by_side["allies"])
    if not rem_ax_hits:
        _flee_damaged_submarines(by_side["axis"])
    next_session["rolled"] = True
    next_session["raw_rolls"] = {"axis": ax_raw, "allies": al_raw}
    next_session["pending_hits"] = {"axis": rem_ax_hits, "allies": rem_al_hits}
    next_session["pending_escort_target"] = None
    next_session["note"] = f"第{b_idx}批投骰完成（轴心{ax_batch}/同盟{al_batch} · 剩余 轴心{rem_ax}/同盟{rem_al}）"


def roll_or_advance_combat(
    session: dict,
    countries: dict[str, Country],
    tiles: dict[str, Tile],
    country_id: str | None = None,
    pending_deployments: Mapping[str, Mapping[str, Mapping[str, int]]] | None = None,
) -> tuple[dict, dict[str, Country], dict[str, Tile]]:
    stage = session["stage"]
    if stage in ("setup", "done"):
        raise ValueError("Cannot roll or advance in current combat stage.")
    next_session = dict(session)
    next_session["tokens"] = [dict(t) for t in session["tokens"]]
    next_countries = dict(countries)
    next_tiles = dict(tiles)
    next_deps = {
        cid: {t_k: dict(tr_map) for t_k, tr_map in t_map.items()}
        for cid, t_map in (pending_deployments or {}).items()
    }
    is_sea = bool(next_session["is_sea"])
    tile_id = next_session["tile_id"]

    if country_id is not None and country_id not in next_session.get("participants", []):
        raise ValueError(f"{country_id} is not a participant in this battle.")

    if not next_session["rolled"]:
        if country_id is not None:
            if country_id not in next_session["participants"]:
                raise ValueError(f"{country_id} is not a participant in this battle.")
            roll_confs = list(next_session.get("roll_confirmations", []))
            if country_id in roll_confs:
                roll_confs.remove(country_id)
            else:
                roll_confs.append(country_id)
            next_session["roll_confirmations"] = roll_confs
            done_sides, total_sides = _confirmed_side_counts(roll_confs, next_session["participants"])
            if done_sides < total_sides:
                next_session["note"] = (
                    f"等待双方确认掷骰 ({done_sides}/{total_sides})"
                )
                return next_session, next_countries, next_tiles
            next_session["roll_confirmations"] = []

        by_side = _tokens_by_side(next_session)
        ax_pow = _compute_stage_power(by_side["axis"], stage, is_sea)
        al_pow = _compute_stage_power(by_side["allies"], stage, is_sea)
        if stage == "surface":
            if next_session.get("surface_advantage") is None:
                next_session["surface_advantage"] = _compute_force_advantage(by_side, is_sea)
            if is_sea:
                has_ax_navy = any(
                    int(t["hp"]) > 0 and not t.get("escaped", False) and t["troop"] in ("BB", "CV", "CR", "SS")
                    for t in by_side["axis"]
                )
                has_al_navy = any(
                    int(t["hp"]) > 0 and not t.get("escaped", False) and t["troop"] in ("BB", "CV", "CR", "SS")
                    for t in by_side["allies"]
                )
                if has_ax_navy and _has_port_support(tile_id, "axis", next_countries, next_tiles):
                    ax_pow = min(MAX_DICE_PER_STAGE, ax_pow + 2)
                if has_al_navy and _has_port_support(tile_id, "allies", next_countries, next_tiles):
                    al_pow = min(MAX_DICE_PER_STAGE, al_pow + 2)
        if ax_pow <= 0 and al_pow <= 0:
            next_session["stage"] = _next_combat_stage(stage, by_side, is_sea)
            return next_session, next_countries, next_tiles
        batch_step = 4 if stage == "bombing" else DICE_BATCH_SIZE
        rem_init = {"axis": ax_pow, "allies": al_pow}
        batch_side = _pick_next_batch_side(rem_init, "", str(next_session.get("first_side", "axis")))
        ax_batch = min(batch_step, ax_pow) if batch_side == "axis" else 0
        al_batch = min(batch_step, al_pow) if batch_side == "allies" else 0
        next_session["remaining_dice"] = {"axis": ax_pow - ax_batch, "allies": al_pow - al_batch}
        next_session["stage_total_dice"] = {"axis": ax_pow, "allies": al_pow}
        next_session["active_batch_side"] = batch_side
        next_session["batch_index"] = 1
        _resolve_stage_dice_batch(
            next_session, by_side, stage, is_sea, tile_id, ax_batch, al_batch, next_countries, next_tiles, next_deps
        )
        if pending_deployments is not None:
            next_session["_updated_pending_deployments"] = next_deps
        return next_session, next_countries, next_tiles

    # Advance batch or stage
    if next_session.get("pending_escort_target") is not None:
        raise ValueError("Resolve pending Cruiser Escort decision before advancing stage.")
    if next_session.get("pending_bombing") or any(next_session.get("pending_bombing_black", {}).values()):
        raise ValueError("Allocate all pending bombing dice before advancing stage.")
    if any(next_session["pending_hits"]["axis"].values()) or any(next_session["pending_hits"]["allies"].values()):
        raise ValueError("Allocate all pending combat hits before advancing stage.")

    rem_dice = dict(next_session.get("remaining_dice", {"axis": 0, "allies": 0}))
    rem_ax = max(0, int(rem_dice.get("axis", 0)))
    rem_al = max(0, int(rem_dice.get("allies", 0)))
    if rem_ax > 0 or rem_al > 0:
        by_side = _tokens_by_side(next_session)
        batch_step = 4 if stage == "bombing" else DICE_BATCH_SIZE
        prev_side = str(next_session.get("active_batch_side", ""))
        batch_side = _pick_next_batch_side(rem_dice, prev_side, str(next_session.get("first_side", "axis")))
        ax_batch = min(batch_step, rem_ax) if batch_side == "axis" else 0
        al_batch = min(batch_step, rem_al) if batch_side == "allies" else 0
        next_session["remaining_dice"] = {"axis": rem_ax - ax_batch, "allies": rem_al - al_batch}
        next_session["active_batch_side"] = batch_side
        next_session["batch_index"] = int(next_session.get("batch_index", 1)) + 1
        _resolve_stage_dice_batch(
            next_session, by_side, stage, is_sea, tile_id, ax_batch, al_batch, next_countries, next_tiles, next_deps
        )
        if pending_deployments is not None:
            next_session["_updated_pending_deployments"] = next_deps
        return next_session, next_countries, next_tiles

    next_session["rolled"] = False
    next_session["roll_confirmations"] = []
    next_session["raw_rolls"] = {}
    if next_session.get("roll_batches"):
        next_session["dice_history"] = [
            *next_session.get("dice_history", []),
            *({"stage": stage, **batch} for batch in next_session["roll_batches"]),
        ]
    next_session["roll_batches"] = []
    next_session["pending_hits"] = {"axis": {}, "allies": {}}
    next_session.pop("pending_bombing", None)
    next_session.pop("bomb_results", None)
    next_session["pending_bombing_black"] = {"axis": 0, "allies": 0}
    next_session["pending_escort_target"] = None
    next_session["remaining_dice"] = {"axis": 0, "allies": 0}
    next_session["stage_total_dice"] = None
    next_session["batch_index"] = 0
    next_session["active_batch_side"] = ""
    if stage in ("air", "bombing"):
        by_side = _tokens_by_side(next_session)
        next_stage = _next_combat_stage(stage, by_side, is_sea)
        next_session["stage"] = next_stage
        if next_stage == "surface":
            next_session["surface_advantage"] = _compute_force_advantage(by_side, is_sea)
        elif next_stage == "done":
            _apply_post_combat_auto_repairs(next_session, next_countries, next_tiles)
    elif stage == "surface":
        next_session["stage"] = "done"
        _apply_post_combat_auto_repairs(next_session, next_countries, next_tiles)
    return next_session, next_countries, next_tiles


def decline_combat_escort(session: dict, country_id: str) -> dict:
    stage = session["stage"]
    if not session["rolled"] or stage != "surface":
        raise ValueError("Cruiser Escort is only available during surface combat.")
    if country_id not in session.get("participants", []):
        raise ValueError(f"{country_id} is not a participant in this battle.")
    esc_target = session.get("pending_escort_target")
    if not isinstance(esc_target, dict):
        raise ValueError("No active Cruiser Escort decision pending.")
    side = _side_of(country_id)
    if side != esc_target.get("side"):
        raise PermissionError("Only defending side can decline Cruiser Escort.")

    next_session = dict(session)
    next_session["tokens"] = [dict(t) for t in session["tokens"]]
    pending = {
        "axis": dict(session["pending_hits"].get("axis", {})),
        "allies": dict(session["pending_hits"].get("allies", {})),
    }
    color = str(esc_target["color"])
    if pending[side].get(color, 0) <= 0:
        raise ValueError(f"No pending {color} hits for {side}.")

    by_side = _tokens_by_side(next_session)
    target_tid = esc_target.get("token_id")
    target = next(
        (
            t for t in by_side[side]
            if (target_tid is None or t.get("token_id") == target_tid)
            and t["country_id"] == esc_target["country_id"]
            and t["unit_id"] == esc_target["unit_id"]
            and t["troop"] == esc_target["troop"]
            and t["stance"] == esc_target["stance"]
            and int(t["hp"]) > 0
            and not t.get("escaped", False)
            and _can_hit_token(color, t, stage, False)
        ),
        None,
    )
    if target is None:
        raise ValueError("Original escort target is no longer valid.")

    target["hp"] = max(0, int(target["hp"]) - 1)
    pending[side][color] -= 1
    if pending[side][color] <= 0:
        pending[side].pop(color, None)
    next_session["pending_escort_target"] = None
    rem, _ = _auto_allocate_hits(pending[side], by_side[side], stage)
    pending[side] = rem
    if not rem:
        _flee_damaged_submarines(by_side[side])
    next_session["pending_hits"] = pending
    return next_session


def assign_bombing_die(
    session: dict,
    country_id: str,
    target_kind: str,
    target_key: str,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    pending_deployments: Mapping[str, dict[str, dict[str, int]]],
    color: str = "black",
) -> tuple[dict, dict[str, Country], dict[str, Tile], dict[str, dict[str, dict[str, int]]]]:
    if session.get("stage") != "bombing" or not session.get("rolled"):
        raise ValueError("Bombing dice can only be assigned during rolled bombing stage.")
    if country_id not in session.get("participants", []):
        raise ValueError(f"{country_id} is not a participant in this battle.")
    attacker_side = _side_of(country_id)
    pending = session.get("pending_bombing")
    if pending:
        if pending["side"] != attacker_side or pending["color"] != color:
            raise ValueError("当前轰炸方或骰子颜色不匹配。")
        dice = pending["dice"]
    else:
        # Older saves stored only unspent black dice.
        dice = ["black"] * int(session.get("pending_bombing_black", {}).get(attacker_side, 0))
        if not dice or color != "black":
            raise ValueError("没有待分配的轰炸骰。")

    next_session = dict(session)
    next_countries = dict(countries)
    next_tiles = dict(tiles)
    next_deps = {
        cid: {t_k: dict(tr_map) for t_k, tr_map in t_map.items()}
        for cid, t_map in pending_deployments.items()
    }
    _resolve_bomb_dice(next_session, attacker_side, dice, next_countries, next_tiles,
                       next_deps, choice=[target_kind, target_key])
    return next_session, next_countries, next_tiles, next_deps


def assign_combat_hit(
    session: dict,
    country_id: str,
    color: str,
    troop: str,
    stance: str,
    actor_country_id: str | None = None,
    unit_id: str | None = None,
) -> dict:
    stage = session["stage"]
    if not session["rolled"] or stage not in ("air", "surface"):
        raise ValueError("Cannot assign hits right now.")
    side = _side_of(country_id)
    next_session = dict(session)
    next_session["tokens"] = [dict(t) for t in session["tokens"]]
    pending = {
        "axis": dict(session["pending_hits"].get("axis", {})),
        "allies": dict(session["pending_hits"].get("allies", {})),
    }
    if pending[side].get(color, 0) <= 0:
        raise ValueError(f"No pending {color} hits for {side}.")
    active_color = next((c for c in COLORS if pending[side].get(c, 0) > 0), None)
    if color != active_color:
        raise ValueError(f"Must resolve {active_color} hits before {color}.")

    if actor_country_id is not None:
        if actor_country_id not in next_session.get("participants", []):
            raise ValueError(f"{actor_country_id} is not a participant in this battle.")
        actor_side = _side_of(actor_country_id)
    else:
        actor_side = None

    by_side = _tokens_by_side(next_session)
    esc_target = next_session.get("pending_escort_target")
    if isinstance(esc_target, dict):
        if actor_side is not None and actor_side != esc_target.get("side"):
            raise PermissionError("Waiting for defending Cruiser Escort decision.")
        if not (stage == "surface" and troop == "CR" and stance == "护航" and color == esc_target.get("color")):
            raise PermissionError("Must intercept with Cruiser Escort (CR 护航) or decline escort.")
        cr_toks = [
            t for t in by_side[side]
            if t["country_id"] == country_id
            and t["troop"] == "CR"
            and t["stance"] == "护航"
            and int(t["hp"]) > 0
            and not t.get("escaped", False)
        ]
        if not cr_toks:
            raise ValueError(f"No alive Cruiser Escort for {country_id}.")
        target = min(cr_toks, key=lambda t: int(t["hp"]))
        target["hp"] = max(0, int(target["hp"]) - 1)
        pending[side][color] -= 1
        if pending[side][color] <= 0:
            pending[side].pop(color, None)
        next_session["pending_escort_target"] = None
        rem, _ = _auto_allocate_hits(pending[side], by_side[side], stage)
        pending[side] = rem
        if not rem:
            _flee_damaged_submarines(by_side[side])
        next_session["pending_hits"] = pending
        return next_session

    allow_escort = _has_escortable_capital(by_side[side], color, stage)
    slot_toks = [t for t in by_side[side] if t["troop"] == troop and t["stance"] == stance]
    valid_slot_toks = [
        t for t in slot_toks
        if int(t["hp"]) > 0 and not t.get("escaped", False) and _can_hit_token(color, t, stage, False)
    ]
    if not valid_slot_toks:
        if actor_side == side and stage == "surface" and troop == "CR" and stance == "护航" and allow_escort:
            raise ValueError("Attacker must select target capital ship first.")
        raise ValueError("No valid target in selected slot.")
    min_hp = min(int(t["hp"]) for t in valid_slot_toks)
    lowest_hp_toks = [t for t in valid_slot_toks if int(t["hp"]) == min_hp]
    country_toks = [t for t in lowest_hp_toks if t["country_id"] == country_id]
    if not country_toks:
        raise ValueError(f"No valid lowest-HP target for {country_id} in selected slot.")
    if unit_id:
        unit_toks = [t for t in country_toks if t["unit_id"] == unit_id]
        if not unit_toks:
            raise ValueError(f"No valid lowest-HP target for {country_id} unit {unit_id} in selected slot.")
        target = unit_toks[0]
    else:
        target = country_toks[0]

    if actor_side is not None and actor_side == side:
        raise PermissionError("Defending side cannot assign hits to non-escort units.")

    if (
        stage == "surface"
        and color in ("green", "red", "black", "white")
        and target["troop"] in ("CV", "BB")
        and _has_alive_cr_escort(by_side[side])
    ):
        next_session["pending_escort_target"] = {
            "side": side,
            "color": color,
            "token_id": target.get("token_id"),
            "country_id": target["country_id"],
            "unit_id": target["unit_id"],
            "troop": target["troop"],
            "stance": target["stance"],
        }
        return next_session

    target["hp"] = max(0, int(target["hp"]) - 1)
    pending[side][color] -= 1
    if pending[side][color] <= 0:
        pending[side].pop(color, None)

    rem, _ = _auto_allocate_hits(pending[side], by_side[side], stage)
    pending[side] = rem
    if not rem:
        _flee_damaged_submarines(by_side[side])
    next_session["pending_hits"] = pending
    return next_session


def repair_combat_unit(
    session: dict,
    country_id: str,
    troop: str,
    stance: str,
    resource: str,
    countries: dict[str, Country],
    tiles: Mapping[str, Tile],
) -> tuple[dict, dict[str, Country]]:
    if session["stage"] != "done":
        raise ValueError("Repairs are only allowed after combat stages finish.")
    next_session = dict(session)
    next_session["tokens"] = [dict(t) for t in session["tokens"]]
    target = next(
        (
            t
            for t in next_session["tokens"]
            if t["country_id"] == country_id
            and t["troop"] == troop
            and t["troop"] != "SS"
            and t["stance"] == stance
            and t["hp"] == 1
            and t["hp"] < t["max_hp"]
            and not t.get("escaped", False)
        ),
        None,
    )
    if target is None:
        raise ValueError("No repairable damaged unit in selected slot.")

    side = _side_of(country_id)
    is_free_ship = (
        bool(session["is_sea"])
        and troop in ("BB", "CV", "CR", "SS")
        and _has_port_support(session["tile_id"], side, countries, tiles)
    )
    next_countries = dict(countries)
    if not is_free_ship:
        c = next_countries[country_id]
        sp = {"oil": c.stockpile.oil, "iron": c.stockpile.iron, "osr": c.stockpile.osr}
        if resource not in sp or sp[resource] <= 0:
            raise ValueError(f"Insufficient {resource} to repair.")
        sp[resource] -= 1
        next_countries[country_id] = replace(
            c, stockpile=Resources(oil=sp["oil"], iron=sp["iron"], osr=sp["osr"])
        )
    target["hp"] = int(target["max_hp"])
    return next_session, next_countries


def countries_needing_repair_decision(
    session: dict, countries: Mapping[str, Country]
) -> list[str]:
    if session.get("stage") != "done":
        return []
    need: list[str] = []
    seen: set[str] = set()
    for tok in session.get("tokens", []):
        cid = str(tok.get("country_id", ""))
        if not cid or cid in seen:
            continue
        if tok.get("escaped", False) or tok.get("troop") == "SS":
            continue
        hp = int(tok.get("hp", 0))
        max_hp = int(tok.get("max_hp", 0))
        if hp == 1 and hp < max_hp:
            c = countries.get(cid)
            if c is not None and (c.stockpile.oil + c.stockpile.iron + c.stockpile.osr) > 0:
                seen.add(cid)
                need.append(cid)
    return need


def _sub_retreat_has_command_token(
    session: dict,
    country_id: str,
    units: Mapping[tuple[str, str], Unit] | None,
) -> bool:
    """Escaped sub retreat is allowed if free Naval Command Tokens + freed battle fleets cover it."""
    if units is None:
        return True
    escaped_cnt = 0
    navy_uids_in_battle: set[str] = set()
    non_retreating_survivors_by_uid: dict[str, int] = {}
    for tok in session.get("tokens", []):
        if str(tok.get("country_id", "")) != country_id:
            continue
        troop = str(tok.get("troop", ""))
        if troop not in ("BB", "CV", "CR", "SS"):
            continue
        uid = str(tok.get("unit_id", ""))
        if not uid:
            continue
        navy_uids_in_battle.add(uid)
        hp = int(tok.get("hp", 0))
        max_hp = int(tok.get("max_hp", 0))
        escaped = bool(tok.get("escaped", False))
        if troop == "SS" and escaped and hp > 0:
            escaped_cnt += 1
        elif hp > 0 and (troop == "SS" or hp >= max_hp or hp > 1):
            non_retreating_survivors_by_uid[uid] = non_retreating_survivors_by_uid.get(uid, 0) + 1
    if escaped_cnt <= 0:
        return False
    freed = sum(1 for uid in navy_uids_in_battle if non_retreating_survivors_by_uid.get(uid, 0) == 0)
    needed = (escaped_cnt + 7) // 8
    return available_command_tokens(country_id, UnitType.NAVY, units) + freed >= needed


def countries_needing_sub_retreat(
    session: dict,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    scenario_id: str = "",
    units: Mapping[tuple[str, str], Unit] | None = None,
) -> list[str]:
    if session.get("stage") != "done" or not session.get("is_sea"):
        return []
    tid = str(session.get("tile_id", ""))
    need: list[str] = []
    seen: set[str] = set()
    for tok in session.get("tokens", []):
        cid = str(tok.get("country_id", ""))
        if not cid or cid in seen:
            continue
        if tok.get("troop") == "SS" and bool(tok.get("escaped", False)) and int(tok.get("hp", 0)) > 0:
            if valid_sub_retreat_tiles(tid, cid, countries, tiles, scenario_id) and _sub_retreat_has_command_token(
                session, cid, units
            ):
                seen.add(cid)
                need.append(cid)
    return need


def escaped_sub_options(
    session: dict,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    scenario_id: str = "",
    units: Mapping[tuple[str, str], Unit] | None = None,
) -> dict[str, dict]:
    if session.get("stage") != "done" or not session.get("is_sea"):
        return {}
    tid = str(session.get("tile_id", ""))
    counts: dict[str, int] = {}
    selected: dict[str, str] = {}
    for tok in session.get("tokens", []):
        if tok.get("troop") == "SS" and bool(tok.get("escaped", False)) and int(tok.get("hp", 0)) > 0:
            cid = str(tok.get("country_id", ""))
            if not cid:
                continue
            counts[cid] = counts.get(cid, 0) + 1
            if cid not in selected:
                rt = tok.get("retreat_to")
                selected[cid] = str(rt) if isinstance(rt, str) and rt else tid
    out: dict[str, dict] = {}
    for cid, cnt in counts.items():
        valid = valid_sub_retreat_tiles(tid, cid, countries, tiles, scenario_id)
        if valid:
            can_retreat = _sub_retreat_has_command_token(session, cid, units)
            entry: dict = {
                "count": cnt,
                "can_retreat": can_retreat,
                "valid_tiles": valid if can_retreat else [],
                "selected_tile": selected.get(cid, tid) if can_retreat else tid,
                "navy_limit": command_token_limit(cid, UnitType.NAVY),
            }
            if not can_retreat:
                entry["blocked_reason"] = "navy_command_limit"
            out[cid] = entry
    return out


def set_sub_retreat(
    session: dict,
    country_id: str,
    dest_tile_id: str,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    scenario_id: str = "",
    units: Mapping[tuple[str, str], Unit] | None = None,
) -> dict:
    if session.get("stage") != "done" or not session.get("is_sea"):
        raise ValueError("仅可在海战结算阶段选择紧急下潜潜艇的撤离海域。")
    tid = str(session.get("tile_id", ""))
    valid = valid_sub_retreat_tiles(tid, country_id, countries, tiles, scenario_id)
    if dest_tile_id != tid and dest_tile_id not in valid:
        raise ValueError(f"潜艇无法从 {tid} 撤离至 {dest_tile_id}。")
    if dest_tile_id != tid and not _sub_retreat_has_command_token(session, country_id, units):
        lim = command_token_limit(country_id, UnitType.NAVY)
        raise ValueError(f"{country_id} 海军指挥兵牌已达上限（{lim}/{lim}），无法拆出独立潜艇编队撤离。")
    next_session = dict(session)
    next_tokens = [dict(t) for t in session.get("tokens", [])]
    matched = 0
    for tok in next_tokens:
        if (
            tok.get("country_id") == country_id
            and tok.get("troop") == "SS"
            and bool(tok.get("escaped", False))
            and int(tok.get("hp", 0)) > 0
        ):
            tok["retreat_to"] = None if dest_tile_id == tid else dest_tile_id
            matched += 1
    if matched == 0:
        raise ValueError("该国在当前海战中没有可撤离的紧急下潜潜艇。")
    next_session["tokens"] = next_tokens
    retreats = dict(session.get("escaped_sub_retreats", {}))
    retreats[country_id] = dest_tile_id
    next_session["escaped_sub_retreats"] = retreats
    return next_session


def extract_retreating_subs(session: dict) -> list[dict]:
    """Return escaped submarine retreats chosen during post-battle debrief."""
    tid = str(session.get("tile_id", ""))
    grouped: dict[tuple[str, str, str], int] = {}
    for tok in session.get("tokens", []):
        if tok.get("troop") != "SS" or not bool(tok.get("escaped", False)) or int(tok.get("hp", 0)) <= 0:
            continue
        dest = tok.get("retreat_to")
        if isinstance(dest, str) and dest and dest != tid:
            key = (str(tok["country_id"]), str(tok["unit_id"]), dest)
            grouped[key] = grouped.get(key, 0) + 1
    return [
        {"country_id": cid, "unit_id": uid, "dest_tile_id": dest, "count": cnt}
        for (cid, uid, dest), cnt in grouped.items()
    ]


def tally_surviving_units(session: dict) -> list[dict]:
    grouped: dict[tuple[str, str], dict] = {}
    for tok in session.get("tokens", []):
        cid = tok["country_id"]
        uid = tok["unit_id"]
        key = (cid, uid)
        if key not in grouped:
            grouped[key] = {"country_id": cid, "unit_id": uid, "strength": {}}
        hp = int(tok["hp"])
        max_hp = int(tok["max_hp"])
        escaped = bool(tok.get("escaped", False))
        if hp <= 0 or (not escaped and tok["troop"] != "SS" and hp == 1 and hp < max_hp):
            continue
        st = grouped[key]["strength"]
        st[tok["troop"]] = st.get(tok["troop"], 0) + 1
    return list(grouped.values())
