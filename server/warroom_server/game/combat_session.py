from collections.abc import Mapping
from dataclasses import replace
from random import choice

from .models import Country, Resources, Tile, Unit, UnitType
from .movement import AXIS_COUNTRIES, are_enemies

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
    {"troop": "bmr", "stance": "港口轰炸", "air": 1, "surface": 4, "surface_label": "轰炸", "hp": 2},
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
    return min(MAX_DICE_PER_STAGE, total)


def _has_port_support(
    sea_tile_id: str, side: str, countries: Mapping[str, Country], tiles: Mapping[str, Tile]
) -> bool:
    for cid, country in countries.items():
        if _side_of(cid) != side:
            continue
        for tid in country.tile_ids:
            t = tiles.get(tid)
            if t is not None and t.port_usable and any(p.sea_tile == sea_tile_id for p in t.ports):
                return True
    return False


def _has_escortable_capital(side_tokens: list[dict], color: str) -> bool:
    target = "CV" if color == "green" else ("BB" if color == "red" else "")
    if not target:
        return False
    return any(
        tok["hp"] > 0 and not tok.get("escaped", False) and tok["troop"] == target
        for tok in side_tokens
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
    if allow_escort and stage == "surface" and troop == "CR" and tok["stance"] == "护航" and color in ("green", "red"):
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
        allow_escort = stage == "surface" and _has_escortable_capital(defender_tokens, c)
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
                allow_escort = stage == "surface" and _has_escortable_capital(side_tokens, c)
                slot_map: dict[tuple[str, str], list[dict]] = {}
                for tok in side_tokens:
                    if _can_hit_token(c, tok, stage, allow_escort):
                        slot_map.setdefault((tok["troop"], tok["stance"]), []).append(tok)
                if not slot_map:
                    if c == "white" and any(hits.get(pc, 0) > 0 for pc in ("yellow", "blue", "green", "red", "black")):
                        break
                    hits.pop(c, None)
                    changed = True
                    break
                if len(slot_map) == 1:
                    only_toks = next(iter(slot_map.values()))
                    target = _pick_lowest_hp_token(only_toks, c, stage, allow_escort)
                    if target is None:
                        hits.pop(c, None)
                        changed = True
                        break
                    target["hp"] = max(0, int(target["hp"]) - 1)
                    hits[c] -= 1
                    if hits[c] <= 0:
                        hits.pop(c, None)
                    auto_applied += 1
                    changed = True
                else:
                    break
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
) -> dict:
    tokens: list[dict] = []
    participants: list[str] = []
    for (cid, uid), unit in sorted(units.items()):
        if unit.tile_id != tile_id or sum(unit.strength.values()) <= 0:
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
                    "country_id": cid,
                    "unit_id": uid,
                    "troop": troop,
                    "stance": sd["stance"],
                    "hp": int(sd["hp"]),
                    "max_hp": int(sd["hp"]),
                    "escaped": False,
                })
    return {
        "tile_id": tile_id,
        "is_sea": tile.is_sea,
        "participants": participants,
        "confirmed_countries": [],
        "stage": "setup",
        "rolled": False,
        "raw_rolls": {},
        "roll_batches": [],
        "pending_hits": {"axis": {}, "allies": {}},
        "remaining_dice": {"axis": 0, "allies": 0},
        "batch_index": 0,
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


def confirm_combat_session(session: dict, country_id: str, confirmed: bool) -> dict:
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

    if next_session["stage"] == "setup" and set(conf) == set(next_session["participants"]):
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
                next_session["raw_rolls"] = {
                    "axis": g_roll if inv_side == "allies" else {},
                    "allies": g_roll if inv_side == "axis" else {},
                }
                g_note = f"驻防掷2骰: 击毁1个{hit_troop}" if hit_troop else "驻防掷2骰: 未命中"
            if ax_b > 0 or al_b > 0:
                next_session["stage"] = "bombing"
                next_session["rolled"] = False
                next_session["note"] = g_note
            else:
                next_session["stage"] = "done"
                next_session["rolled"] = has_land_inv
                next_session["note"] = g_note or "无轰炸或地面交战兵力，战斗结束"
        else:
            next_session["stage"] = "air"
            next_session["rolled"] = False
    return next_session


def _apply_bombing_resource_losses(
    tile_id: str,
    is_sea: bool,
    attacker_side: str,
    raw_hits: dict[str, int],
    countries: dict[str, Country],
    tiles: Mapping[str, Tile],
) -> dict[str, int]:
    rem_oil = int(raw_hits.get("red", 0))
    rem_iron = int(raw_hits.get("blue", 0))
    rem_osr = int(raw_hits.get("yellow", 0))
    totals = {"oil": 0, "iron": 0, "osr": 0}
    if rem_oil + rem_iron + rem_osr <= 0:
        return totals

    owner_by_tile: dict[str, str] = {}
    for cid, c in countries.items():
        for tid in c.tile_ids:
            owner_by_tile[tid] = cid

    targets: list[tuple[str, Resources]] = []
    if is_sea:
        for l_tid, l_tile in tiles.items():
            if l_tile.is_sea or not l_tile.ports or not l_tile.port_usable:
                continue
            l_owner = owner_by_tile.get(l_tid)
            if l_owner is None or _side_of(l_owner) == attacker_side:
                continue
            for p in l_tile.ports:
                if p.sea_tile == tile_id:
                    targets.append((l_owner, p.production))
        sea_tile = tiles.get(tile_id)
        if sea_tile is not None:
            for conv in sea_tile.convoys:
                if _side_of(conv.country_id) != attacker_side:
                    targets.append((conv.country_id, conv.resources))
    else:
        t_obj = tiles.get(tile_id)
        l_owner = owner_by_tile.get(tile_id)
        if t_obj is not None and l_owner is not None and _side_of(l_owner) != attacker_side:
            targets.append((l_owner, t_obj.base_production))

    for owner, cap in targets:
        c = countries.get(owner)
        if c is None:
            continue
        sp = c.stockpile
        lo = min(rem_oil, cap.oil, sp.oil)
        li = min(rem_iron, cap.iron, sp.iron)
        ls = min(rem_osr, cap.osr, sp.osr)
        rem_oil -= lo
        rem_iron -= li
        rem_osr -= ls
        if lo + li + ls > 0:
            countries[owner] = replace(
                c,
                stockpile=Resources(oil=sp.oil - lo, iron=sp.iron - li, osr=sp.osr - ls),
            )
            totals["oil"] += lo
            totals["iron"] += li
            totals["osr"] += ls
    return totals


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
) -> None:
    adv = _compute_force_advantage(by_side, is_sea)
    ax_raw = roll_d12_batch(ax_batch)
    al_raw = roll_d12_batch(al_batch)
    b_idx = int(next_session.get("batch_index", 1))
    rem = next_session.get("remaining_dice", {"axis": 0, "allies": 0})
    rem_ax = int(rem.get("axis", 0))
    rem_al = int(rem.get("allies", 0))
    batch_tag = f"第{b_idx}批" if (b_idx > 1 or rem_ax > 0 or rem_al > 0) else ""
    batches = list(next_session.get("roll_batches", []))
    batches.append({"batch": b_idx, "axis": dict(ax_raw), "allies": dict(al_raw)})
    next_session["roll_batches"] = batches

    if stage == "bombing":
        ax_loss = _apply_bombing_resource_losses(
            tile_id, is_sea, "axis", ax_raw, next_countries, next_tiles
        )
        al_loss = _apply_bombing_resource_losses(
            tile_id, is_sea, "allies", al_raw, next_countries, next_tiles
        )
        next_session["rolled"] = True
        next_session["raw_rolls"] = {"axis": ax_raw, "allies": al_raw}
        next_session["pending_hits"] = {"axis": {}, "allies": {}}
        if not is_sea and (ax_raw.get("white", 0) + al_raw.get("white", 0)) > 0:
            t_obj = next_tiles.get(tile_id)
            if t_obj is not None:
                next_tiles[tile_id] = replace(t_obj, railway_usable=False, port_usable=False)
        prefix = f"轰炸{batch_tag}结算" if batch_tag else "轰炸结算"
        next_session["note"] = (
            f"{prefix}: 轴心扣同盟[油-{ax_loss['oil']} 钢-{ax_loss['iron']} 民-{ax_loss['osr']}] | "
            f"同盟扣轴心[油-{al_loss['oil']} 钢-{al_loss['iron']} 民-{al_loss['osr']}]"
        )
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
    if batch_tag:
        next_session["note"] = f"{batch_tag}投骰完成（轴心{ax_batch}/同盟{al_batch} · 剩余 轴心{rem_ax}/同盟{rem_al}）"
    else:
        next_session["note"] = "骰子结果已同步"


def roll_or_advance_combat(
    session: dict,
    countries: dict[str, Country],
    tiles: dict[str, Tile],
) -> tuple[dict, dict[str, Country], dict[str, Tile]]:
    stage = session["stage"]
    if stage in ("setup", "done"):
        raise ValueError("Cannot roll or advance in current combat stage.")
    next_session = dict(session)
    next_session["tokens"] = [dict(t) for t in session["tokens"]]
    next_countries = dict(countries)
    next_tiles = dict(tiles)
    is_sea = bool(next_session["is_sea"])
    tile_id = next_session["tile_id"]

    if not next_session["rolled"]:
        by_side = _tokens_by_side(next_session)
        ax_pow = _compute_stage_power(by_side["axis"], stage, is_sea)
        al_pow = _compute_stage_power(by_side["allies"], stage, is_sea)
        if stage == "surface" and is_sea:
            if _has_port_support(tile_id, "axis", next_countries, next_tiles) and any(t["hp"] > 0 for t in by_side["axis"]):
                ax_pow = min(MAX_DICE_PER_STAGE, ax_pow + 2)
            if _has_port_support(tile_id, "allies", next_countries, next_tiles) and any(t["hp"] > 0 for t in by_side["allies"]):
                al_pow = min(MAX_DICE_PER_STAGE, al_pow + 2)
        ax_batch = min(DICE_BATCH_SIZE, ax_pow)
        al_batch = min(DICE_BATCH_SIZE, al_pow)
        next_session["remaining_dice"] = {"axis": ax_pow - ax_batch, "allies": al_pow - al_batch}
        next_session["batch_index"] = 1
        _resolve_stage_dice_batch(
            next_session, by_side, stage, is_sea, tile_id, ax_batch, al_batch, next_countries, next_tiles
        )
        return next_session, next_countries, next_tiles

    # Advance batch or stage
    if any(next_session["pending_hits"]["axis"].values()) or any(next_session["pending_hits"]["allies"].values()):
        raise ValueError("Allocate all pending combat hits before advancing stage.")

    rem_dice = next_session.get("remaining_dice", {"axis": 0, "allies": 0})
    rem_ax_dice = max(0, int(rem_dice.get("axis", 0)))
    rem_al_dice = max(0, int(rem_dice.get("allies", 0)))
    if rem_ax_dice > 0 or rem_al_dice > 0:
        by_side = _tokens_by_side(next_session)
        ax_batch = min(DICE_BATCH_SIZE, rem_ax_dice)
        al_batch = min(DICE_BATCH_SIZE, rem_al_dice)
        next_session["remaining_dice"] = {
            "axis": rem_ax_dice - ax_batch,
            "allies": rem_al_dice - al_batch,
        }
        next_session["batch_index"] = int(next_session.get("batch_index", 1)) + 1
        _resolve_stage_dice_batch(
            next_session, by_side, stage, is_sea, tile_id, ax_batch, al_batch, next_countries, next_tiles
        )
        return next_session, next_countries, next_tiles

    next_session["rolled"] = False
    next_session["raw_rolls"] = {}
    next_session["roll_batches"] = []
    next_session["pending_hits"] = {"axis": {}, "allies": {}}
    next_session["remaining_dice"] = {"axis": 0, "allies": 0}
    next_session["batch_index"] = 0
    if stage == "air":
        by_side = _tokens_by_side(next_session)
        ax_b = _compute_stage_power(by_side["axis"], "bombing", is_sea)
        al_b = _compute_stage_power(by_side["allies"], "bombing", is_sea)
        next_session["stage"] = "surface" if (ax_b == 0 and al_b == 0) else "bombing"
    elif stage == "bombing":
        by_side = _tokens_by_side(next_session)
        if not by_side["axis"] or not by_side["allies"]:
            next_session["stage"] = "done"
        else:
            next_session["stage"] = "surface"
    elif stage == "surface":
        next_session["stage"] = "done"
    return next_session, next_countries, next_tiles


def assign_combat_hit(
    session: dict, country_id: str, color: str, troop: str, stance: str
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

    by_side = _tokens_by_side(next_session)
    allow_escort = stage == "surface" and _has_escortable_capital(by_side[side], color)
    slot_toks = [t for t in by_side[side] if t["troop"] == troop and t["stance"] == stance]
    target = _pick_lowest_hp_token(slot_toks, color, stage, allow_escort)
    if target is None:
        raise ValueError("No valid target in selected slot.")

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
    target["hp"] = 2
    return next_session, next_countries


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
        if not escaped and (hp <= 0 or (hp == 1 and hp < max_hp)):
            continue
        st = grouped[key]["strength"]
        st[tok["troop"]] = st.get(tok["troop"], 0) + 1
    return list(grouped.values())
