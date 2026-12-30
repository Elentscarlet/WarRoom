"""Autoregressive Eastern Front V3 RL environment, legal action masks, and encoders.

Autoregressive PLANNING loop (100% masked legal actions):
  1. pick_unit: choose a remaining movable unit (or STOP to finish orders).
  2. pick_dest: choose a legal destination for the selected unit (land, railway, sea, or air).
  3. Commit order into partial plan & update live GNN draft overlays on the map.
  4. Repeat until `max_orders` reached, no movable units remain, or STOP chosen.
  5. pick_bid: independently choose integer `oil_bid` in `[0, min(max_bid, MAX_BID)]`.

Also provides upgraded V3 `production` (pure arm/inf templates + safe factory placement)
and `battle` (stance enumeration + pure-air-raid AA awareness) encoders.
"""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from contextlib import contextmanager
from dataclasses import asdict, replace
import hashlib
from itertools import combinations
from math import tanh
import random

import numpy as np

from server.warroom_server.ai.decision import Decision, _production_order, _validate_battle_answer
from server.warroom_server.ai.decision_tree import PROFILES, DecisionTreeOpponent, StrategyProfile
from server.warroom_server.ai.manager import advance
from server.warroom_server.ai.resource_policy import flexible_payment
from server.warroom_server.game.engine import GameEngine
from server.warroom_server.game.models import UnitType
from server.warroom_server.game.movement import _required_pinned_troops, find_movement_route
from server.warroom_server.game.phases import OfficerAssignments, Phase
from server.warroom_server.game.production import UNIT_PRODUCTION_COSTS
from server.warroom_server.scenarios import get_data_dir
from .front import (
    GROUND,
    FrontPlan,
    RailPlan,
    PRIOR_SCALE,
    VALUE,
    battle_tactics_bonus,
    board_combined_arms_bonus,
    build_value,
    prefer_capture,
    production_mix,
)


SIDE = {"GER": "axis", "SOV": "allies"}
OTHER = {"GER": "SOV", "SOV": "GER"}
CAP = {"GER": "G1", "SOV": "R1"}
TROOPS = ("inf", "art", "arm", "ftr", "bmr", "BB", "CV", "CR", "SS")
MAX_BID_CHOICES = 8
OIL_PROFILES = {"high_oil": (4, 3), "low_oil": (0, 1)}


def opening_oil(profile: str, index: int) -> int:
    """Alternate prices without consuming the combat or policy RNG."""
    prices = OIL_PROFILES[profile]
    return prices[index % len(prices)]

# Player openings for German sparring only. Order matters for rail travel and pinning.
SOVIET_OPENINGS = {
    "sov_r6": ("21-R6", "11-R6", "29-R6", "67-R6", "66-R6", "34-R6", "58-R6", "26-R6", "13-R5"),
    "sov_r6_g9": ("26-R6", "34-R6", "58-R6", "66-R6", "21-R6", "11-R6", "13-R5", "29-G9", "67-G9"),
}


def _soviet_opening(name):
    orders = []
    for command in SOVIET_OPENINGS[name]:
        uid, dst = command.split("-")
        orders.append({"unit_id": uid, "to_tile_id": dst})
    return {"oil_bid": 3, "orders": orders}


def _start_state():
    return GameEngine.from_scenario(
        {"GER": "p1", "SOV": "p2"},
        OfficerAssignments("p1"),
        scenario_path=get_data_dir() / "eastern_front.json",
    ).state


BOARD = _start_state().tiles
IDS = sorted(BOARD)
INDEX = {tid: i for i, tid in enumerate(IDS)}
ADJ = np.array([[float(a == b or b in BOARD[a].neighbor_ids) for b in IDS] for a in IDS], np.float32)
ADJ /= ADJ.sum(1, keepdims=True)

LAND_GRAPH = {
    k: tuple(sorted(t for t in v.neighbor_ids if t in INDEX and not BOARD[t].is_sea and t[0] in "GR"))
    for k, v in BOARD.items()
    if not v.is_sea and k[0] in "GR"
}


def _bfs_land_dist(starts: list[str]) -> dict[str, int]:
    dist = dict.fromkeys(starts, 0)
    q = deque(starts)
    while q:
        cur = q.popleft()
        for nb in LAND_GRAPH.get(cur, ()):
            if nb not in dist:
                dist[nb] = dist[cur] + 1
                q.append(nb)
    return dist


DIST_TO_CAP = {
    "G1": _bfs_land_dist(["G1"]),
    "R1": _bfs_land_dist(["R1"]),
}

# Node feature dimension:
# 6 global + 10 static/tile + 18 unit strengths (own/opp x 9 troops) + 5 live draft-plan channels = 39
NODE_DIM = 39
# Unified action feature dimension for strategy (autoregressive), production, and battle.
STRAT_ACT_DIM = 36
PROD_ACT_DIM = 30
BATTLE_ACT_DIM = 22


def _empty_draft() -> dict:
    return {
        "orders": [],
        "used": set(),
        "selected_uid": None,
        "out_army": Counter(),
        "in_army": Counter(),
        "in_air": Counter(),
        "attacks": 0,
        "attack_strength": 0,
        "rails": 0,
    }


def graph(s, cid: str, draft: dict | None = None, last_opp_bid: int = -1, max_orders: int = 9) -> np.ndarray:
    """Encode public board state + live autoregressive draft-plan overlays into (N_tiles, NODE_DIM)."""
    foe = OTHER[cid]
    own, opp = s.countries[cid], s.countries[foe]
    strength = defaultdict(Counter)
    for (country, _), u in s.units.items():
        strength[country, u.tile_id].update(u.strength)

    dr = draft or _empty_draft()
    sel_uid = dr.get("selected_uid")
    sel_tile = s.units[cid, sel_uid].tile_id if (sel_uid and (cid, sel_uid) in s.units) else ""
    step_frac = len(dr["orders"]) / max(1, max_orders)

    common = [
        min(2.0, s.round_state.round_number / 30.0),
        float(cid == "GER"),
        own.stress / 20.0,
        opp.stress / 20.0,
        own.stockpile.oil / 10.0,
        opp.stockpile.oil / 10.0,
    ]
    rows = []
    own_cap, foe_cap = CAP[cid], CAP[foe]
    for tid in IDS:
        t = s.tiles[tid]
        row = common + [
            float(tid in own.tile_ids),
            float(tid in opp.tile_ids),
            float(t.is_capital),
            float(t.in_conflict),
            t.victory_points / 5.0,
            t.production_unit_limit / 5.0,
            float(t.is_sea),
            t.bomb_tokens / 4.0,
            float(tid == own_cap),
            float(tid == foe_cap),
        ]
        row.extend(strength[c, tid][tr] / 5.0 for c in (cid, foe) for tr in TROOPS)
        row.extend([
            float(tid == sel_tile),
            dr["out_army"][tid] / 8.0,
            dr["in_army"][tid] / 8.0,
            dr["in_air"][tid] / 6.0,
            step_frac if last_opp_bid < 0 else (last_opp_bid / 6.0),
        ])
        rows.append(row)
    return np.asarray(rows, dtype=np.float32)


def legal_destinations_for_unit(state, cid: str, uid: str, *, rail_paths=None) -> list[tuple[str, str, int, int]]:
    """Return exact legal destinations `[(dst, mode, path_len, movable_strength), ...]` for `(cid, uid)`.

    Matches `Decision._submit_plan` validation 1-to-1 so zero illegal orders can ever pass the mask.
    """
    unit = state.units.get((cid, uid))
    if unit is None or unit.is_carrier_air:
        return []
    total_size = sum(unit.strength.values())
    if total_size <= 0:
        return []
    src = unit.tile_id
    src_tile = state.tiles[src]
    # Narrow candidate tile pool by unit branch for fast exact route validation.
    if unit.unit_type == UnitType.AIR_FORCE:
        pool = set(src_tile.neighbor_ids)
        for nb in list(pool):
            if nb in state.tiles:
                pool.update(state.tiles[nb].neighbor_ids)
        pool.discard(src)
    elif unit.unit_type == UnitType.NAVY:
        pool = {nb for nb in src_tile.neighbor_ids if nb in state.tiles and state.tiles[nb].is_sea}
        for nb in list(pool):
            pool.update(t for t in state.tiles[nb].neighbor_ids if t in state.tiles and state.tiles[t].is_sea)
        pool.discard(src)
    else:
        # Army: adjacent land/sea tiles + any own land tile reachable via intact friendly railway.
        pool = set(src_tile.neighbor_ids)
        if not src_tile.is_sea and src_tile.railway_usable and src in state.railways:
            pool.update(t for t in state.countries[cid].tile_ids if t in state.tiles and not state.tiles[t].is_sea)
        pool.discard(src)

    legal: list[tuple[str, str, int, int]] = []
    for dst in sorted(pool):
        if dst not in state.tiles:
            continue
        try:
            path, mode = find_movement_route(
                cid,
                unit,
                dst,
                state.countries,
                state.tiles,
                state.units,
                state.railways,
                pact_active=state.pact_active,
                scenario_id=state.scenario_id,
            )
        except ValueError:
            continue
        if not path or len(path) < 2:
            continue
        pinned = _required_pinned_troops(
            unit,
            cid,
            src_tile,
            state.units,
            pact_active=state.pact_active,
            next_tile=state.tiles[path[1]],
            countries=state.countries,
        )
        movable = total_size - pinned
        if movable <= 0:
            continue
        legal.append((dst, mode, len(path) - 1, movable))
        if rail_paths is not None and mode == "rail":
            rail_paths[uid, dst] = path
    return legal


def _unit_strength_counts(state, cid: str):
    foe = OTHER[cid]
    my_army, my_air = Counter(), Counter()
    en_army, en_air = Counter(), Counter()
    for (owner, _), u in state.units.items():
        cnt = sum(u.strength.values())
        if cnt <= 0:
            continue
        if owner == cid:
            if u.unit_type == UnitType.ARMY:
                my_army[u.tile_id] += cnt
            elif u.unit_type == UnitType.AIR_FORCE:
                my_air[u.tile_id] += cnt
        elif owner == foe:
            if u.unit_type == UnitType.ARMY:
                en_army[u.tile_id] += cnt
            elif u.unit_type == UnitType.AIR_FORCE:
                en_air[u.tile_id] += cnt
    return my_army, my_air, en_army, en_air


def encode_pick_unit(
    state,
    cid: str,
    draft: dict,
    legal_by_uid: dict[str, list[tuple[str, str, int, int]]],
    max_orders: int,
    last_opp_bid: int = -1,
    teacher_uid: str | None = None,
):
    """Sub-step A: choose next unit to order, or STOP (action 0)."""
    foe = OTHER[cid]
    own_cap, foe_cap = CAP[cid], CAP[foe]
    my_army, _, en_army, _ = _unit_strength_counts(state, cid)
    dist_foe = DIST_TO_CAP[foe_cap]
    dist_own = DIST_TO_CAP[own_cap]

    x = graph(state, cid, draft, last_opp_bid=last_opp_bid, max_orders=max_orders)
    choices: list[str | None] = [None]  # None = STOP
    rows: list[list[float]] = []
    targets: list[np.ndarray] = []

    # Action 0: STOP issuing further orders
    stop_row = [1.0, 0.0, 0.0, 1.0]  # stage=[pick_unit, pick_dest, pick_bid], is_stop=1
    stop_row.extend([
        len(draft["orders"]) / max(1, max_orders),
        draft["attacks"] / max(1, max_orders),
        draft["attack_strength"] / 20.0,
        draft["rails"] / max(1, max_orders),
        len(legal_by_uid) / 15.0,
    ])
    stop_row.extend([0.0] * (STRAT_ACT_DIM - len(stop_row)))
    rows.append(stop_row)
    stop_tgt = np.full(len(IDS), 1.0 / len(IDS), dtype=np.float32)
    targets.append(stop_tgt)

    for uid in sorted(legal_by_uid):
        dests = legal_by_uid[uid]
        u = state.units[cid, uid]
        src = u.tile_id
        t = state.tiles[src]
        size = sum(u.strength.values())
        max_mov = max(m for _, _, _, m in dests)
        can_attack = any(dst in state.countries[foe].tile_ids for dst, _, _, _ in dests)
        can_rail = any(mode == "rail" for _, mode, _, _ in dests)
        row = [
            1.0, 0.0, 0.0,  # stage one-hot: pick_unit
            0.0,            # is_stop
            float(u.unit_type == UnitType.ARMY),
            float(u.unit_type == UnitType.AIR_FORCE),
            float(u.unit_type == UnitType.NAVY),
            size / 8.0,
            max_mov / 8.0,
            len(dests) / 10.0,
            float(can_attack),
            float(can_rail),
            float(src == own_cap),
            float(t.in_conflict),
            dist_foe.get(src, 8) / 8.0,
            dist_own.get(src, 8) / 8.0,
            my_army[src] / 12.0,
            en_army[src] / 12.0,
            draft["out_army"][src] / 8.0,
            draft["in_army"][src] / 8.0,
            len(draft["orders"]) / max(1, max_orders),
            u.strength.get("inf", 0) / 6.0,
            u.strength.get("art", 0) / 6.0,
            u.strength.get("arm", 0) / 6.0,
            u.strength.get("ftr", 0) / 6.0,
            u.strength.get("bmr", 0) / 4.0,
        ]
        row.extend([0.0] * (STRAT_ACT_DIM - len(row)))
        if "tactics" in draft:
            row[-1] = 0.65 * max(draft["tactics"][uid].values()) / PRIOR_SCALE
            if uid in draft.get("urgent", ()):
                row[-1] = min(1.0, row[-1] + 1.5 / PRIOR_SCALE)
        rows.append(row)
        tgt = np.zeros(len(IDS), dtype=np.float32)
        tgt[INDEX[src]] = 1.0
        targets.append(tgt)
        choices.append(uid)

    label = -1
    if teacher_uid == "__STOP__":
        label = 0
    elif teacher_uid is not None and teacher_uid in choices:
        label = choices.index(teacher_uid)
    tag = ("turn", state.round_state.round_number, False)
    return ("strategy", x, np.asarray(rows, dtype=np.float32), np.asarray(targets, dtype=np.float32), label, tag), choices


def encode_pick_dest(
    state,
    cid: str,
    uid: str,
    draft: dict,
    dests: list[tuple[str, str, int, int]],
    max_orders: int,
    last_opp_bid: int = -1,
    teacher_dst: str | None = None,
):
    """Sub-step B: choose a legal destination for the selected unit `uid`."""
    foe = OTHER[cid]
    own_cap, foe_cap = CAP[cid], CAP[foe]
    own_tiles = set(state.countries[cid].tile_ids)
    foe_tiles = set(state.countries[foe].tile_ids)
    my_army, my_air, en_army, en_air = _unit_strength_counts(state, cid)
    dist_foe = DIST_TO_CAP[foe_cap]
    dist_own = DIST_TO_CAP[own_cap]

    u = state.units[cid, uid]
    src = u.tile_id
    dr_view = dict(draft, selected_uid=uid)
    x = graph(state, cid, dr_view, last_opp_bid=last_opp_bid, max_orders=max_orders)

    rows: list[list[float]] = []
    targets: list[np.ndarray] = []
    choices: list[tuple[str, str, int]] = []  # (dst, mode, movable)

    for dst, mode, plen, movable in dests:
        t = state.tiles[dst]
        is_attack = dst in foe_tiles
        is_own = dst in own_tiles
        is_neutral = (not is_attack) and (not is_own)
        eff_friendly = my_army[dst] + draft["in_army"][dst] + (movable if u.unit_type == UnitType.ARMY else 0)
        eff_air = my_air[dst] + draft["in_air"][dst] + (movable if u.unit_type == UnitType.AIR_FORCE else 0)
        row = [
            0.0, 1.0, 0.0,  # stage one-hot: pick_dest
            float(mode == "rail"),
            float(is_attack),
            float(is_own),
            float(is_neutral),
            float(dst == foe_cap),
            float(dst == own_cap),
            float(t.in_conflict),
            float(t.can_produce_units),
            float(t.is_sea),
            plen / 5.0,
            movable / 8.0,
            dist_foe.get(dst, 8) / 8.0,
            (dist_foe.get(src, 8) - dist_foe.get(dst, 8)) / 6.0,
            dist_own.get(dst, 8) / 8.0,
            t.victory_points / 5.0,
            t.base_production.oil / 3.0,
            t.base_production.iron / 3.0,
            t.base_production.osr / 3.0,
            t.bomb_tokens / 4.0,
            my_army[dst] / 12.0,
            en_army[dst] / 12.0,
            en_air[dst] / 6.0,
            draft["in_army"][dst] / 12.0,
            draft["in_air"][dst] / 6.0,
            (eff_friendly - en_army[dst]) / 12.0,
            eff_air / 8.0,
            float(u.unit_type == UnitType.ARMY),
            float(u.unit_type == UnitType.AIR_FORCE),
            float(u.strength.get("arm", 0) > 0),
            float(u.strength.get("bmr", 0) > 0),
            len(draft["orders"]) / max(1, max_orders),
        ]
        row.extend([0.0] * (STRAT_ACT_DIM - len(row)))
        if "tactics" in draft:
            row[-1] = draft["tactics"][uid][dst] / PRIOR_SCALE
        rows.append(row)
        tgt = np.zeros(len(IDS), dtype=np.float32)
        tgt[INDEX[dst]] = 1.0
        targets.append(tgt)
        choices.append((dst, mode, movable))

    label = -1
    if teacher_dst is not None:
        for i, (dst, _, _) in enumerate(choices):
            if dst == teacher_dst:
                label = i
                break
    tag = ("turn", state.round_state.round_number, False)
    return ("strategy", x, np.asarray(rows, dtype=np.float32), np.asarray(targets, dtype=np.float32), label, tag), choices


def encode_pick_bid(
    state,
    cid: str,
    draft: dict,
    max_bid: int,
    max_orders: int,
    last_opp_bid: int = -1,
    teacher_bid: int | None = None,
    *,
    v32: bool = True,
):
    """Sub-step C: independently pick integer oil bid in `[0, min(max_bid, MAX_BID_CHOICES)]`."""
    foe = OTHER[cid]
    own = state.countries[cid]
    opp = state.countries[foe]
    own_cap = CAP[cid]
    my_army, _, en_army, _ = _unit_strength_counts(state, cid)
    cap_danger = en_army[own_cap] + sum(en_army[nb] for nb in LAND_GRAPH.get(own_cap, ()))

    x = graph(state, cid, draft, last_opp_bid=last_opp_bid, max_orders=max_orders)
    upper = min(max_bid, MAX_BID_CHOICES)
    bids = list(range(upper + 1))
    # Keep the learned opening. Respond only to an observed competitive bid,
    # never to a pending planning_bids entry from this round.
    preferred_bid = None
    if v32 and cid == "SOV" and last_opp_bid >= 2:
        expected = min(opp.stockpile.oil, last_opp_bid)
        # Don't chase an expensive auction. Keep at least two oil for production.
        if expected + 1 <= min(3, max_bid - 2):
            preferred_bid = expected + 1

    # Target vector highlights tiles receiving draft orders (or capital if holding).
    tgt = np.zeros(len(IDS), dtype=np.float32)
    if draft["orders"]:
        for o in draft["orders"]:
            tgt[INDEX[o["to_tile_id"]]] += 1.0 / len(draft["orders"])
    else:
        tgt[INDEX[own_cap]] = 1.0

    rows: list[list[float]] = []
    targets: list[np.ndarray] = []
    for b in bids:
        rem_oil = max(0, own.stockpile.oil - b)
        can_arm = min(rem_oil, own.stockpile.iron // 2, own.stockpile.osr)
        row = [
            0.0, 0.0, 1.0,  # stage one-hot: pick_bid
            b / 8.0,
            b / max(1, max_bid),
            float(b == 0),
            float(b == 1),
            float(b == 2),
            float(b == 3),
            float(b == 4),
            float(b >= 5),
            rem_oil / 10.0,
            can_arm / 6.0,
            opp.stockpile.oil / 10.0,
            (b - last_opp_bid) / 6.0 if last_opp_bid >= 0 else 0.0,
            float(last_opp_bid >= 0),
            float(last_opp_bid >= 0 and b == last_opp_bid + 1),
            len(draft["orders"]) / max(1, max_orders),
            draft["attacks"] / max(1, max_orders),
            draft["attack_strength"] / 20.0,
            draft["rails"] / max(1, max_orders),
            float(cap_danger > my_army[own_cap]),
            cap_danger / 15.0,
        ]
        row.extend([0.0] * (STRAT_ACT_DIM - len(row)))
        if "rail_bid" in draft:
            row[-1] = max(-1.0, min(1.0, float(b == preferred_bid) + draft["rail_bid"][b] / PRIOR_SCALE))
        else:
            row[-1] = float(b == preferred_bid)
        rows.append(row)
        targets.append(tgt.copy())

    label = -1
    if teacher_bid is not None:
        clamped = max(0, min(upper, int(teacher_bid)))
        label = bids.index(clamped)
    tag = ("turn", state.round_state.round_number, True)
    return ("strategy", x, np.asarray(rows, dtype=np.float32), np.asarray(targets, dtype=np.float32), label, tag), bids


def encode_production(state, cid: str, d: Decision, teacher_bot: DecisionTreeOpponent | None = None, *, v32=True):
    """V3 production candidates: includes pure arm/inf, air parity, anti-bombing safe hubs, and stress relief."""
    ctx = d.payload()
    sites = ctx["sites"]
    stock = dict(ctx["nations"][cid]["stockpile"])
    costs = {k: asdict(v) for k, v in UNIT_PRODUCTION_COSTS.items()}
    foe = OTHER[cid]
    own_cap, foe_cap = CAP[cid], CAP[foe]
    dist_foe = DIST_TO_CAP[foe_cap]
    dist_own = DIST_TO_CAP[own_cap]

    plans, rows, targets = [], [], []
    # The same budget as repair and morale. Prefer steel for relief when
    # armor production is constrained by oil or civilian supplies.
    relief = flexible_payment(state, cid, ctx["relief_cost"]) if v32 and ctx["max_relief"] else {}
    steel_surplus = v32 and stock["iron"] >= max(10, 2 * min(stock["oil"], stock["osr"]) + 4)
    seen = set()

    def add(plan: dict):
        items = plan["allocations"]
        if steel_surplus:
            # Keep at least one infantry purchase and one oil for initiative.
            # Upgrade spare infantry to armor without using extra factory slots.
            totals = Counter()
            for group in items.values():
                totals.update(group)
            left = Counter(stock)
            left.subtract(plan["relief_payment"])
            for tr, count in totals.items():
                left.subtract({k: cost * count for k, cost in costs[tr].items()})
            upgrades = min(totals["inf"] - 1, left["oil"] - 1, (left["iron"] - 4) // 2)
            if upgrades > 0:
                items = {t: dict(group) for t, group in items.items()}
                for group in items.values():
                    n = min(upgrades, group.get("inf", 0))
                    if n:
                        group["arm"] = group.get("arm", 0) + n
                        group["inf"] -= n
                        if not group["inf"]:
                            del group["inf"]
                        upgrades -= n
                plan = dict(plan, allocations=items)
        key = (
            tuple(sorted((t, k, n) for t, g in items.items() for k, n in g.items())),
            tuple(sorted(plan["relief_payment"].items())),
        )
        if key in seen:
            return
        seen.add(key)
        try:
            accepted = _production_order(state, cid, ctx, costs, plan)
        except ValueError:
            return
        counts = accepted["units"]
        remaining = accepted["remaining"]
        total = sum(counts.values())
        dist_vec = np.zeros(len(IDS), dtype=np.float32)
        for t, g in items.items():
            dist_vec[INDEX[t]] = sum(g.values()) / max(total, 1)
        row = [counts.get(k, 0) / 6.0 for k in TROOPS]
        row.extend(stock[k] / 12.0 for k in ("oil", "iron", "osr"))
        row.extend(remaining[k] / 12.0 for k in ("oil", "iron", "osr"))
        row.extend([
            total / 10.0,
            float(accepted["relief_count"]),
            ctx["max_relief"] / 20.0,
            sum(sites.values()) / 12.0,
            float(dist_vec[INDEX[own_cap]]),
            float(sum(v * dist_foe.get(t, 6) / 6.0 for t, v in zip(IDS, dist_vec))),
            max(0, stock["oil"] - remaining["oil"]) / 8.0,
        ])
        row.extend([0.0] * (PROD_ACT_DIM - len(row)))
        if v32:
            row[-1] = production_mix(items, state=state, cid=cid) / PRIOR_SCALE
        rows.append(row)
        targets.append(dist_vec)
        plans.append(plan)

    # Candidate 0 (and teacher): DecisionTreeOpponent's full-capacity + anti-bombing production plan!
    teacher_plan = teacher_bot.decide(d) if teacher_bot is not None else d.offline()
    if v32 and teacher_plan["relief_payment"] and relief:
        # Reallocate only if the same purchases remain valid.
        paid = sum(teacher_plan["relief_payment"].values())
        preferred = flexible_payment(state, cid, paid)
        if preferred:
            add(dict(teacher_plan, relief_payment=preferred))
    if not plans:
        add(teacher_plan)

    # Relief payment variants
    payments = [{}]
    if relief:
        payments.append(relief)
    elif teacher_plan.get("relief_payment"):
        payments.append(teacher_plan["relief_payment"])
    elif ctx["max_relief"] and stock["osr"] >= ctx["relief_cost"]:
        payments.append({"osr": ctx["relief_cost"]})

    # Fixed V3 factory orderings (avoid dumping Soviet units in Siberia R16!)
    def _site_order(mode: str) -> list[str]:
        if mode == "capital_safe":
            return sorted(
                sites,
                key=lambda t: (
                    0 if t == own_cap else 1,
                    0 if state.tiles[t].railway_usable and state.railways.get(t) else 1,
                    dist_own.get(t, 8),
                    dist_foe.get(t, 8),
                    t,
                ),
            )
        # frontline_railed: nearest railed factory to enemy capital
        return sorted(
            sites,
            key=lambda t: (
                0 if state.tiles[t].railway_usable and state.railways.get(t) else 1,
                dist_foe.get(t, 8),
                t,
            ),
        )

    # V3 build templates: includes pure arm+inf (no forced artillery!), air-focus, and balanced mixed builds.
    build_templates = (
        ("arm", "inf"),                        # pure armor + infantry (core macro!)
        ("arm", "arm", "inf", "inf"),          # heavy armor priority
        ("ftr", "arm", "inf"),                 # 1-2 fighters + armor + inf
        ("arm", "inf", "ftr"),                 # armor first, leftover oil -> ftr
        ("bmr", "arm", "inf"),                 # bomber + armor + inf
        ("arm", "art", "inf"),                 # 3-branch combined arms
        ("inf", "arm"),                        # infantry-first line hold
    )
    if steel_surplus:
        # Add an oil-free outlet when civilian supplies are abundant and oil is low.
        build_templates += (("arm", "art", "art", "inf"),)
    if v32:
        # Two support types, then concentrate the remaining budget in one arm (1+1+N).
        for main in ("arm", "art", "inf"):
            support = tuple(k for k in ("inf", "art", "arm") if k != main)
            build_templates += (support + (main,) * 6,)
        # Also add a site-aware completion template that fills missing colors on the top factory first.
        cap_sites = _site_order("capital_safe")
        if cap_sites:
            top_tid = cap_sites[0]
            present = Counter()
            for (owner, _), u in state.units.items():
                if owner == cid and u.tile_id == top_tid and u.unit_type == UnitType.ARMY:
                    present.update(u.strength)
            for k in GROUND:
                present[k] += int(state.pending_deployments.get(cid, {}).get(top_tid, {}).get(k, 0))
            missing = tuple(k for k in ("arm", "art", "inf") if present.get(k, 0) == 0)
            if missing and len(missing) < 3:
                main_arm = max(GROUND, key=lambda k: (present.get(k, 0) > 1, present.get(k, 0), VALUE[k]))
                build_templates += (missing + (main_arm,) * 6,)
    for pay in payments:
        for tpl in build_templates:
            for pmode in ("capital_safe", "frontline_railed"):
                rem = Counter(stock)
                rem.subtract(pay)
                alloc: dict[str, dict[str, int]] = {}
                site_list = _site_order(pmode)
                # Greedy priority fill across template (spend all oil/iron/osr cleanly)
                if tpl in (("arm", "inf"), ("ftr", "arm", "inf"), ("arm", "inf", "ftr"), ("bmr", "arm", "inf")):
                    # Priority mode: exhaust each tier in order (cap ftr/bmr at 2 so armor isn't starved)
                    built_counts = Counter()
                    for tid in site_list:
                        for _ in range(sites[tid]):
                            picked = None
                            for tr in tpl:
                                if tr in ("ftr", "bmr") and built_counts[tr] >= 2:
                                    continue
                                if all(rem[k] >= v for k, v in costs[tr].items()):
                                    picked = tr
                                    break
                            if picked is None:
                                break
                            rem.subtract(costs[picked])
                            built_counts[picked] += 1
                            a = alloc.setdefault(tid, {})
                            a[picked] = a.get(picked, 0) + 1
                else:
                    cursor = 0
                    for tid in site_list:
                        for _ in range(sites[tid]):
                            for shift in range(len(tpl)):
                                i = (cursor + shift) % len(tpl)
                                tr = tpl[i]
                                if not all(rem[k] >= v for k, v in costs[tr].items()):
                                    continue
                                rem.subtract(costs[tr])
                                a = alloc.setdefault(tid, {})
                                a[tr] = a.get(tr, 0) + 1
                                cursor = (i + 1) % len(tpl)
                                break
                            else:
                                break
                add({"allocations": alloc, "relief_payment": pay, "reserve_reason": "资源或产能限制"})

    tag = ("turn", state.round_state.round_number, True)
    return ("production", graph(state, cid), np.asarray(rows, dtype=np.float32), np.asarray(targets, dtype=np.float32), 0, tag), plans


def encode_battle(state, cid: str, d: Decision, teacher_bot: DecisionTreeOpponent | None = None, *, v32=True):
    """V3 battle stance candidates (all binary combos + splits + DecisionTree teacher at index 0)."""
    b = d.payload()["battle"]
    counts = b["forces"][cid]
    allowed = b["allowed"]
    teacher_stances = (teacher_bot.decide(d) if teacher_bot is not None else d.offline())["stances"]
    modes = [teacher_stances]
    dual = [k for k, opts in allowed.items() if len(opts) > 1]
    for n in range(len(dual) + 1):
        for flips in combinations(dual, n):
            modes.append({k: {opts[int(k in flips)]: counts[k]} for k, opts in allowed.items()})
    for k in dual:
        if counts[k] > 1:
            a, b2 = allowed[k][:2]
            half = counts[k] // 2
            modes.append({**modes[0], k: {a: half, b2: counts[k] - half}})

    actions, plans, seen = [], [], set()
    foe = OTHER[cid]
    builds = state.pending_deployments.get(foe, {}).get(b["tile_id"], {})
    mission = None
    if v32 and not b["is_sea"] and b["owner"] == foe and counts.get("bmr") and build_value(builds):
        capture = prefer_capture(Counter(counts), Counter(b["forces"].get(foe, {})))
        mission = "空地支援" if capture else "战略轰炸"
    for mode in modes:
        if mission:
            mode = {**mode, "bmr": {mission: counts["bmr"]}}
        alloc = _validate_battle_answer(cid, b, {"stances": mode})
        v = tuple(
            alloc.get(k, {}).get(stance, 0)
            for k in TROOPS
            for stance in (allowed.get(k, []) + ["", ""])[:2]
        )
        if v in seen:
            continue
        seen.add(v)
        actions.append(
            [num / 6.0 for num in v]
            + [float(b["is_sea"]), float(b["owner"] == cid), b.get("vp", 0) / 5.0, float(b.get("capital", False))]
        )
        plans.append({"stances": alloc})

    targets = np.zeros((len(plans), len(IDS)), dtype=np.float32)
    targets[:, INDEX[b["tile_id"]]] = 1.0
    tag = (state.round_state.round_number, b["tile_id"])
    return ("battle", graph(state, cid), np.asarray(actions, dtype=np.float32), targets, 0, tag), plans


def board_score(state, cid: str) -> float:
    """Public board evaluation (VP + unit value differential) for mild per-round dense shaping."""
    foe = OTHER[cid]
    own_vp = sum(state.tiles[t].victory_points for t in state.countries[cid].tile_ids if t in state.tiles)
    foe_vp = sum(state.tiles[t].victory_points for t in state.countries[foe].tile_ids if t in state.tiles)
    own_u = sum(VALUE.get(tr, 1) * n for (ow, _), u in state.units.items() if ow == cid for tr, n in u.strength.items())
    foe_u = sum(VALUE.get(tr, 1) * n for (ow, _), u in state.units.items() if ow == foe for tr, n in u.strength.items())
    # Count construction before deployment too: destroying it denies the
    # opponent its value, capturing it also adds that value to our side.
    own_u += sum(map(build_value, state.pending_deployments.get(cid, {}).values()))
    foe_u += sum(map(build_value, state.pending_deployments.get(foe, {}).values()))
    def risk(country):
        cap = CAP[country]
        defenders = sum(sum(u.strength.values()) for (owner, _), u in state.units.items()
                        if owner == country and u.tile_id == cap and u.unit_type == UnitType.ARMY)
        threat = capital_pressure(state, country)
        if cap not in state.countries[country].tile_ids:
            return 1.0
        return max(0, threat - defenders) / max(1, threat)
    ca_diff = board_combined_arms_bonus(state, cid) - board_combined_arms_bonus(state, foe)
    return (own_vp - foe_vp) / 20.0 + (own_u - foe_u) / 80.0 + 0.35 * (risk(foe) - risk(cid)) + 0.06 * ca_diff


def battle_reward(rep: dict, cid: str) -> float:
    foe = OTHER[cid]
    def losses(k: str) -> float:
        return (
            sum(VALUE.get(t, 1) * n for t, n in rep.get("casualties", {}).get(k, {}).items())
            + 0.5 * sum(rep.get("bomb_resource_losses", {}).get(k, {}).values())
        )
    owner = rep.get("captured_by")
    base = tanh((losses(foe) - losses(cid) + 4.0 * ((owner == cid) - (owner == foe))) / 8.0)
    return base + battle_tactics_bonus(rep, cid, foe)


def _no_split_teacher(seed: int) -> DecisionTreeOpponent:
    """DecisionTree teacher with split disabled so every order maps 1-to-1 to an existing unit ID."""
    base = PROFILES["balanced"]
    prof = StrategyProfile(
        name="teacher_nosplit",
        attack_ratio=base.attack_ratio,
        bid_aggression=base.bid_aggression,
        air_parity_ratio=base.air_parity_ratio,
        bombing_bias=base.bombing_bias,
        art_cap_ratio=base.art_cap_ratio,
        split_aggressiveness=0.0,
        epsilon=0.0,
    )
    return DecisionTreeOpponent(profile=prof, seed=seed)


def capital_pressure(state, cid):
    """Hostile ground troops already on the capital or free to enter in one move."""
    cap = CAP[cid]
    tile = state.tiles[cap]
    # Multiple stacks on the same tile share pinning. Count only the net
    # strength that can leave, even if each individual stack could move first.
    adjacent = Counter()
    pressure = 0
    for (owner, _), u in state.units.items():
        if u.unit_type != UnitType.ARMY:
            continue
        size = sum(u.strength.values())
        if u.tile_id == cap and owner == OTHER[cid]:
            pressure += size
        elif u.tile_id in tile.neighbor_ids:
            source = state.tiles[u.tile_id]
            if not source.is_sea:
                adjacent[u.tile_id] += size if owner == OTHER[cid] else -size
            elif owner == OTHER[cid]:
                pinned = _required_pinned_troops(
                    u, owner, source, state.units, pact_active=state.pact_active,
                    next_tile=tile, countries=state.countries,
                )
                pressure += max(0, size - pinned)
    pressure += sum(max(0, size) for size in adjacent.values())
    return pressure


def _defend_capital(state, cid, legal, draft, max_orders, front, rail):
    """Retain real defenders before counting any relief that might be cut off."""
    cap = CAP[cid]
    if cap not in state.countries[cid].tile_ids or not max_orders:
        return
    need = capital_pressure(state, cid)
    if not need:
        return
    garrison = [(sum(u.strength.values()), uid) for (owner, uid), u in state.units.items()
                if owner == cid and u.tile_id == cap and u.unit_type == UnitType.ARMY]
    for size, uid in sorted(garrison, reverse=True):
        legal.pop(uid, None)
        need -= size
        if need <= 0:
            return
    # Prefer the largest reachable reserve. Keep an immediate enemy-capital
    # strike available, and leave the network orders for the rest of the front.
    options = []
    for uid, destinations in legal.items():
        u = state.units[cid, uid]
        if u.unit_type != UnitType.ARMY or any(d[0] == CAP[OTHER[cid]] for d in destinations):
            continue
        for dst, mode, length, movable in destinations:
            if dst == cap:
                options.append((movable, -length, uid, mode))
    for movable, _, uid, mode in sorted(options, reverse=True)[:min(2, max_orders)]:
        draft["orders"].append({"unit_id": uid, "to_tile_id": cap})
        draft["used"].add(uid)
        draft["in_army"][cap] += movable
        draft["out_army"][state.units[cid, uid].tile_id] += movable
        draft["rails"] += int(mode == "rail")
        front.commit(uid, cap, movable)
        rail.commit(uid, cap, movable)
        del legal[uid]
        need -= movable
        if need <= 0:
            break


def fighters_only(unit):
    return unit.unit_type == UnitType.AIR_FORCE and not unit.strength.get("bmr")


def empty_fighter_targets(state, cid, orders=()):
    """Enemy land where fighters can neither engage a target nor support another force."""
    empty = {t for t in state.countries[OTHER[cid]].tile_ids if not state.tiles[t].is_sea}
    destinations = {o["unit_id"]: o["to_tile_id"] for o in orders}
    for (owner, uid), unit in state.units.items():
        if owner == OTHER[cid]:
            empty.discard(unit.tile_id)
        elif owner == cid and not fighters_only(unit):
            empty.discard(destinations.get(uid, unit.tile_id))
    return empty


def planning_steps(d: Decision, last_opp: int = -1, teacher: DecisionTreeOpponent | None = None, *,
                   v32=True, patrol=False, patch1_policy=False, precomputed_legal=None, opening_bid=None,
                   avoid_empty_raids=False):
    """Share the exact unit, destination and bid masks between rollout and live play."""
    s, cid = d._state, d._cid
    ctx = d.payload()
    max_orders = int(ctx["max_orders"])
    max_bid = int(ctx["max_bid"])
    use_teacher = teacher is not None

    # Compute optional no-split teacher sequence for BC alignment.
    t_orders: list[tuple[str, str]] = []
    if use_teacher:
        t_plan = teacher.decide(d)
        if t_plan.get("surrender"):
            return t_plan
        t_orders = [(o["unit_id"], o["to_tile_id"]) for o in t_plan.get("orders", [])]

    # Precompute exact legal destinations for all own units once per PLANNING turn.
    rail_paths = {}
    if precomputed_legal is not None:
        legal_by_uid = {uid: list(v) for uid, v in precomputed_legal.items()}
        for uid, dests in legal_by_uid.items():
            if any(mode == "rail" for _, mode, _, _ in dests):
                legal_destinations_for_unit(s, cid, uid, rail_paths=rail_paths)
    else:
        legal_by_uid: dict[str, list[tuple[str, str, int, int]]] = {}
        for (owner, uid), u in sorted(s.units.items()):
            if owner != cid or sum(u.strength.values()) <= 0:
                continue
            dests = legal_destinations_for_unit(s, cid, uid, rail_paths=rail_paths)
            if patrol and u.unit_type == UnitType.NAVY and not u.dived:
                from server.warroom_server.game.movement import navy_round_trip_paths
                paths = navy_round_trip_paths(cid, u.tile_id, s.countries, s.tiles, s.scenario_id)
                if paths:
                    pinned = _required_pinned_troops(
                        u, cid, s.tiles[u.tile_id], s.units, pact_active=s.pact_active,
                        next_tile=s.tiles[paths[0][1]], countries=s.countries)
                    movable = sum(u.strength.values()) - pinned
                    if movable > 0:
                        dests.append((u.tile_id, "step", 2, movable))
            if dests:
                legal_by_uid[uid] = dests

    draft = _empty_draft()
    front = FrontPlan(s, cid, OTHER[cid], patch1_policy=patch1_policy) if v32 else None
    if front is not None:
        foe = OTHER[cid]
        enemy_land = {t for t in s.countries[foe].tile_ids if t in LAND_GRAPH}
        enemy_land.update(u.tile_id for (c, _), u in s.units.items()
                          if c == foe and u.unit_type == UnitType.ARMY and u.tile_id in LAND_GRAPH)
        rail = RailPlan(s, cid, foe, legal_by_uid, rail_paths, _bfs_land_dist(sorted(enemy_land)),
                        last_opp, min(max_bid, MAX_BID_CHOICES))
        draft["urgent"] = rail.stalled & rail.can_advance
        _defend_capital(s, cid, legal_by_uid, draft, max_orders, front, rail)
    t_remaining = list(t_orders)

    # Autoregressive loop: pick_unit -> pick_dest -> commit -> repeat
    while len(draft["orders"]) < max_orders and legal_by_uid:
        # Recompute from the original routes so a newly committed army or bomber
        # can unlock support. Mask both picks before sampling, including training.
        options = legal_by_uid
        if avoid_empty_raids:
            empty = empty_fighter_targets(s, cid, draft["orders"])
            options = {}
            for uid, dests in legal_by_uid.items():
                if fighters_only(s.units[cid, uid]):
                    dests = [route for route in dests if route[0] not in empty]
                if dests:
                    options[uid] = dests
            if not options:
                break
        if front is not None:
            draft["tactics"] = {
                uid: {dst: max(-PRIOR_SCALE, min(PRIOR_SCALE,
                           front.score(uid, dst, movable) + rail.adjustment(uid, dst)))
                      for dst, _, _, movable in dests}
                for uid, dests in options.items()
            }
        t_uid = None
        if use_teacher:
            # Drop any teacher orders whose unit was already ordered or unavailable.
            t_remaining = [(u0, d0) for (u0, d0) in t_remaining if u0 in options]
            t_uid = t_remaining[0][0] if t_remaining else "__STOP__"

        feat_u, unit_choices = encode_pick_unit(
            s, cid, draft, options, max_orders, last_opp_bid=last_opp, teacher_uid=t_uid
        )
        dice = random.getstate()
        idx_u = yield cid, feat_u
        random.setstate(dice)
        chosen_uid = unit_choices[idx_u]
        if chosen_uid is None:
            break  # STOP chosen

        dests = options[chosen_uid]
        t_dst = None
        if use_teacher:
            t_dst = next((d0 for (u0, d0) in t_remaining if u0 == chosen_uid), None)
        feat_d, dest_choices = encode_pick_dest(
            s, cid, chosen_uid, draft, dests, max_orders, last_opp_bid=last_opp, teacher_dst=t_dst
        )
        dice = random.getstate()
        idx_d = yield cid, feat_d
        random.setstate(dice)
        chosen_dst, chosen_mode, chosen_mov = dest_choices[idx_d]

        # Commit chosen order into draft state & update live overlays
        u_obj = s.units[cid, chosen_uid]
        if front is not None:
            front.commit(chosen_uid, chosen_dst, chosen_mov)
            rail.commit(chosen_uid, chosen_dst, chosen_mov)
        draft["orders"].append({"unit_id": chosen_uid, "to_tile_id": chosen_dst})
        draft["used"].add(chosen_uid)
        del legal_by_uid[chosen_uid]
        if u_obj.unit_type == UnitType.ARMY:
            draft["out_army"][u_obj.tile_id] += chosen_mov
            draft["in_army"][chosen_dst] += chosen_mov
        elif u_obj.unit_type == UnitType.AIR_FORCE:
            draft["in_air"][chosen_dst] += chosen_mov
        if chosen_dst in s.countries[OTHER[cid]].tile_ids:
            draft["attacks"] += 1
            draft["attack_strength"] += chosen_mov
        if chosen_mode == "rail":
            draft["rails"] += 1

    # Independent oil bid step
    if opening_bid is not None and s.round_state.round_number == 1:
        # The opponent still plans its own moves. Never sample or train a
        # policy action for a bid supplied by the opening schedule.
        chosen_bid = min(opening_bid, max_bid)
    elif max_bid > 0:
        if front is not None:
            draft["rail_bid"] = [rail.bid_score(b) for b in range(min(max_bid, MAX_BID_CHOICES) + 1)]
        # Initiative-aware teacher bid for warmup (PPO unshackles bid_head to learn Nash bidding).
        init_t_bid = None
        if use_teacher:
            if draft["attacks"] >= 2 or draft["attack_strength"] >= 8:
                init_t_bid = min(max_bid, max(2, (last_opp + 1) if 0 <= last_opp <= 3 else 2))
            elif draft["attacks"] >= 1 or len(draft["orders"]) >= 3:
                init_t_bid = min(max_bid, max(1, (last_opp + 1) if 0 <= last_opp <= 2 else 2))
            else:
                init_t_bid = 0
        feat_b, bid_choices = encode_pick_bid(
            s, cid, draft, max_bid, max_orders, last_opp_bid=last_opp, teacher_bid=init_t_bid,
            v32=v32 and not patch1_policy,
        )
        dice = random.getstate()
        idx_b = yield cid, feat_b
        random.setstate(dice)
        chosen_bid = bid_choices[idx_b]
    else:
        chosen_bid = 0

    return {"oil_bid": chosen_bid, "orders": draft["orders"]}


class CRNDiceStream:
    """Common Random Numbers (CRN) dice stream keyed deterministically by battle identity.

    Ensures two different action choices compared on the same seed experience identical
    D12 dice outcomes for each `(round, tile, stage, batch_index, side)`, dramatically
    shrinking variance without touching Python's global `random` state.
    """

    def __init__(self, base_seed: int):
        self.base_seed = int(base_seed)
        self._counters: Counter = Counter()

    def roll_batch(self, count: int, key: tuple) -> dict[str, int]:
        from server.warroom_server.game.combat_session import COLORS, DICE_FACES
        idx = self._counters[key]
        self._counters[key] = idx + 1
        h = hashlib.blake2b(f"{self.base_seed}:{key}:{idx}".encode(), digest_size=8).digest()
        rng = random.Random(int.from_bytes(h, "big"))
        counts = {c: 0 for c in COLORS}
        for _ in range(max(0, int(count))):
            counts[rng.choice(DICE_FACES)] += 1
        return counts


@contextmanager
def _patch_combat_dice(crn_stream: CRNDiceStream | None, state_getter):
    """Temporarily route `combat_session.roll_d12_batch` through a CRN stream."""
    if crn_stream is None:
        yield
        return
    import server.warroom_server.game.combat_session as _cs
    orig_roll = _cs.roll_d12_batch

    def _crn_roll(count: int) -> dict[str, int]:
        st = state_getter()
        rnd = st.round_state.round_number if st is not None else 0
        sess_keys = tuple(sorted(st.combat_sessions.keys())) if (st is not None and st.combat_sessions) else ()
        if sess_keys:
            tid = sess_keys[0]
            sess = st.combat_sessions[tid]
            key = (rnd, tid, sess.get("stage", ""), int(sess.get("batch_index", 0)), int(count))
        else:
            key = (rnd, "", "", 0, int(count))
        return crn_stream.roll_batch(count, key)

    _cs.roll_d12_batch = _crn_roll
    try:
        yield
    finally:
        _cs.roll_d12_batch = orig_roll


def episode_v3(
    seed: int,
    strategy_learners: set[str],
    production_learners: set[str],
    battle_learners: set[str],
    dt_opponents: dict[str, DecisionTreeOpponent] | None = None,
    *,
    limit: int = 40,
    ledger: list | None = None,
    use_teacher: bool = True,
    legacy_countries=frozenset(),
    observe=None,
    opening_plans=None,
    observe_state=None,
    on_finish=None,
    patch1_policy=False,
    soviet_opening: str | None = None,
    opponent_opening_bid: tuple[str, int] | None = None,
    combat_mode: str = "stochastic",
    use_micro_solver: bool = False,
    use_movement_search: bool = False,
    crn_stream: CRNDiceStream | None = None,
    rao_blackwell_battle_reward: bool = False,
):
    """Coroutine driving one Eastern Front game with autoregressive strategy decisions."""
    if combat_mode not in ("stochastic", "expected"):
        raise ValueError(f"Unsupported combat_mode: {combat_mode!r}")
    if soviet_opening is not None and (soviet_opening not in SOVIET_OPENINGS or "SOV" not in strategy_learners):
        raise ValueError("A Soviet opening requires a known plan and a Soviet strategy controller")
    bid_country, bid = opponent_opening_bid if opponent_opening_bid is not None else (None, None)
    if opponent_opening_bid is not None:
        if bid_country not in strategy_learners or type(bid) is not int or not 0 <= bid <= MAX_BID_CHOICES:
            raise ValueError("Opening bid requires a strategy controller and a valid oil price")
        if soviet_opening and bid_country == "SOV":
            raise ValueError("Scripted Soviet openings already include a bid")
    dice = random.Random(seed).getstate()
    engine = GameEngine.from_scenario(
        {"GER": "p1", "SOV": "p2"},
        OfficerAssignments("p1"),
        scenario_path=get_data_dir() / "eastern_front.json",
    )
    random.setstate(dice)

    dt_map = dt_opponents or {}
    teacher_bots = {c: _no_split_teacher(seed + (1 if c == "SOV" else 0)) for c in SIDE} if use_teacher else {}
    last_revealed_bids: dict[str, int] = {"GER": -1, "SOV": -1}
    expected_battle_rewards: dict[tuple[int, str], dict[str, float]] = {}

    def defer(e, country, tid=None):
        if country in dt_map:
            return False
        if tid is not None:
            return country in battle_learners
        if e.state.round_state.phase == Phase.PRODUCTION:
            return country in production_learners
        return country in strategy_learners and e.state.round_state.phase == Phase.PLANNING

    def _record_rb_reward(state_now, tid_now: str) -> None:
        if not rao_blackwell_battle_reward:
            return
        from .combat_solver import solve_battle_stances
        rnd = state_now.round_state.round_number
        if (rnd, tid_now) in expected_battle_rewards:
            return
        res = solve_battle_stances(state_now, "GER", tid_now)
        val_ger = float(res["value"])
        expected_battle_rewards[(rnd, tid_now)] = {
            "GER": tanh(val_ger / 8.0),
            "SOV": tanh(-val_ger / 8.0),
        }

    def _advance_step(country: str) -> None:
        if country in dt_map:
            dt_map[country].act(engine, country)
        else:
            is_modern = country not in legacy_countries
            advance(
                engine,
                country,
                defer=defer,
                adaptive=is_modern,
                micro_solver=bool(use_micro_solver and is_modern),
                movement_search=bool(use_movement_search and is_modern),
            )

    last_eval = 0
    for _ in range(5000):
        s = engine.state
        if observe_state is not None:
            observe_state(s)
        if s.game_winner or s.round_state.round_number > limit:
            if on_finish is not None:
                on_finish(s)
            if ledger is not None:
                ledger.extend(s.battle_reports)
                if rao_blackwell_battle_reward and expected_battle_rewards:
                    for (rnd, tid_b), rmap in expected_battle_rewards.items():
                        ledger.append({"stage": "rb_eval", "round": rnd, "tile_id": tid_b, **rmap})
                # A win during combat still needs a distinct end-of-turn value.
                ledger.append({"stage": "round_eval", "round": last_eval + 1,
                               **{c: board_score(s, c) for c in SIDE}})
            return s.game_winner or "timeout", s.round_state.round_number

        phase = s.round_state.phase
        if ledger is not None and phase == Phase.PLANNING and last_eval != s.round_state.round_number:
            last_eval = s.round_state.round_number
            ledger.append({"stage": "round_eval", "round": last_eval, **{c: board_score(s, c) for c in SIDE}})
        if phase == Phase.ECONOMY:
            engine.settle_economy("p1", expected_round=s.round_state.round_number)
            continue

        # Capture revealed bids once turn_order_picker_queue opens (100% public info!).
        if phase == Phase.PLANNING and s.turn_order_picker_queue and len(s.planning_bids) == 2:
            for c, b in s.planning_bids.items():
                last_revealed_bids[c] = int(b)

        # Autoregressive PLANNING for strategy learners
        if phase == Phase.PLANNING and not s.turn_order_picker_queue:
            cid = next((c for c in ("GER", "SOV") if c in strategy_learners and c not in s.planning_bids), None)
            # A scripted first turn can also precede a search bot's normal decisions.
            if not cid and s.round_state.round_number == 1 and opening_plans:
                cid = next((c for c in opening_plans if c not in s.planning_bids), None)
            if cid:
                d = Decision(s, cid)
                if s.round_state.round_number == 1 and opening_plans and cid in opening_plans:
                    plan = opening_plans[cid]
                elif soviet_opening and cid == "SOV" and s.round_state.round_number == 1:
                    # Submit normally but do not attribute scripted decisions to a policy.
                    plan = _soviet_opening(soviet_opening)
                else:
                    plan = yield from planning_steps(
                        d, last_revealed_bids[OTHER[cid]], teacher_bots.get(cid),
                        v32=cid not in legacy_countries, patch1_policy=patch1_policy,
                        opening_bid=bid if cid == bid_country else None,
                    )
                result = d.submit(engine, plan)
                if observe is not None:
                    observe(d, plan, result)
                continue

        # Production phase for learners
        if phase == Phase.PRODUCTION and not s.production_assigning:
            cid = next((c for c in ("GER", "SOV") if c in production_learners and c not in s.phase_confirmations), None)
            if cid:
                d = Decision(s, cid)
                feat, plans = encode_production(s, cid, d, teacher_bot=teacher_bots.get(cid), v32=cid not in legacy_countries)
                dice = random.getstate()
                idx = yield cid, feat
                random.setstate(dice)
                result = d.submit(engine, plans[idx])
                if observe is not None:
                    observe(d, plans[idx], result)
                continue

        # Combat stances for learners
        if phase == Phase.COMBAT and battle_learners:
            pair = next(
                (
                    (c, tid)
                    for tid, sess in sorted(s.combat_sessions.items())
                    if sess["stage"] == "setup" and len(sess["participants"]) > 1
                    for c in ("GER", "SOV")
                    if c in battle_learners and c in sess["participants"] and c not in sess["confirmed_countries"]
                ),
                None,
            )
            if pair:
                cid, tid = pair
                d = Decision(s, cid, tid)
                if use_micro_solver and cid not in legacy_countries:
                    from .combat_solver import solve_battle_stances
                    sol = solve_battle_stances(s, cid, tid)
                    d.submit(engine, {"stances": sol["stances"]})
                    continue
                feat, plans = encode_battle(s, cid, d, teacher_bot=teacher_bots.get(cid),
                                            v32=cid not in legacy_countries)
                dice = random.getstate()
                idx = yield cid, feat
                random.setstate(dice)
                d.submit(engine, plans[idx])
                continue

        # Advance non-learner actions (DecisionTree opponents or standard manager micro)
        before = engine.state
        with _patch_combat_dice(crn_stream, lambda: engine.state):
            for country in ("GER", "SOV"):
                if engine.state.game_winner:
                    break
                _advance_step(country)
        if engine.state is not before:
            continue

        # Scheduler combat progression
        if engine.state.round_state.phase == Phase.COMBAT:
            if not engine.state.combat_sessions:
                open_c = sorted(k for k, t in engine.state.tiles.items() if t.in_conflict and not t.conflict_flipped)
                if open_c:
                    engine.combat_open_session(open_c[0])
                    if rao_blackwell_battle_reward:
                        _record_rb_reward(engine.state, open_c[0])
                    continue
            else:
                tid, sess = next(iter(engine.state.combat_sessions.items()))
                if rao_blackwell_battle_reward and sess["stage"] == "setup":
                    _record_rb_reward(engine.state, tid)
                if sess["stage"] == "done":
                    if sess.get("controller_candidates"):
                        engine.combat_select_controller(tid, sess["controller_candidates"][0])
                    else:
                        engine.combat_finalize(tid)
                elif combat_mode == "expected" and sess["stage"] != "setup":
                    from .combat_solver import apply_expected_combat_to_session
                    ns, nc, nt, nd = apply_expected_combat_to_session(
                        sess, engine.state.countries, engine.state.tiles, engine.state.pending_deployments
                    )
                    next_sessions = dict(engine.state.combat_sessions)
                    next_sessions[tid] = ns
                    engine._state = replace(
                        engine.state,
                        version=engine.state.version + 1,
                        combat_sessions=next_sessions,
                        countries=nc,
                        tiles=nt,
                        pending_deployments=nd,
                    )
                else:
                    with _patch_combat_dice(crn_stream, lambda: engine.state):
                        engine.combat_roll_or_advance(tid)
                        engine.combat_auto_roll(tid)
                continue
        raise RuntimeError(f"V3 episode stalled: seed={seed} round={engine.state.round_state}")
    return "timeout", engine.state.round_state.round_number


def rollout_v3(
    seeds,
    controllers: dict,
    player: tuple[str, str],
    choose,
    *,
    dt_opponents_factory=None,
    soviet_openings: dict[int, str] | None = None,
    opponent_bids: dict[int, int] | None = None,
    deterministic: bool = False,
    use_teacher: bool = True,
    limit: int = 40,
    combat_mode: str = "stochastic",
    use_micro_solver: bool = False,
    use_movement_search: bool = False,
    use_crn: bool = False,
    rao_blackwell_battle_reward: bool = False,
):
    """Batch autoregressive rollouts across multiple games, collecting transitions only for `player`."""
    if soviet_openings and player[1] != "GER":
        raise ValueError("Scripted Soviet openings are opponents for Germany only")
    strat_c = {c for c in SIDE if ("strategy", c) in controllers}
    prod_c = {c for c in SIDE if ("production", c) in controllers}
    bat_c = {c for c in SIDE if ("battle", c) in controllers}

    legacy = {c for (_, c), net in controllers.items() if getattr(net, "legacy", False)}
    active = {}
    stats = Counter()
    paths = []

    for seed in seeds:
        logs = []
        dt_ops = dt_opponents_factory(seed) if dt_opponents_factory is not None else {}
        crn = CRNDiceStream(seed) if use_crn else None
        gen = episode_v3(
            seed,
            strat_c,
            prod_c,
            bat_c,
            dt_opponents=dt_ops,
            limit=limit,
            ledger=logs,
            use_teacher=use_teacher,
            legacy_countries=legacy,
            soviet_opening=soviet_openings.get(seed) if soviet_openings else None,
            opponent_opening_bid=((OTHER[player[1]], opponent_bids[seed])
                                  if opponent_bids and seed in opponent_bids else None),
            combat_mode=combat_mode,
            use_micro_solver=use_micro_solver,
            use_movement_search=use_movement_search,
            crn_stream=crn,
            rao_blackwell_battle_reward=rao_blackwell_battle_reward,
        )
        active[seed] = [gen, logs, [], None]

    while active:
        groups = defaultdict(list)
        for seed in list(active):
            gen, logs, path, action = active[seed]
            try:
                cid, features = gen.send(action)
                groups[features[0], cid].append((seed, features))
            except StopIteration as end:
                outcome, _turn = end.value
                cid = player[1]
                score = 0.0 if outcome in ("timeout", "draw") else (1.0 if outcome == SIDE[cid] else -1.0)
                stats[outcome if score == 0.0 else ("win" if score > 0.0 else "loss")] += 1
                reports = {(r.get("round"), r.get("tile_id")): r for r in logs if r.get("stage") == "结算"}
                rb_evals = {(r.get("round"), r.get("tile_id")): r[cid] for r in logs if r.get("stage") == "rb_eval"}
                round_evals = {r["round"]: r[cid] for r in logs if r.get("stage") == "round_eval"}
                if path:
                    for i, rec in enumerate(path):
                        tag = rec[0][-1]
                        r_step = 0.0
                        if isinstance(tag, tuple) and len(tag) == 3 and tag[0] == "turn":
                            rnd = tag[1]
                            # Zero oil can omit the bid step. Reward the last decision once.
                            last_action = i + 1 == len(path) or path[i + 1][0][-1][1] != rnd
                            if last_action and rnd in round_evals:
                                next_val = round_evals.get(rnd + 1)
                                if next_val is not None:
                                    r_step = 0.12 * tanh((next_val - round_evals[rnd]) * 2.5)
                        elif isinstance(tag, tuple) and len(tag) == 2:
                            if rao_blackwell_battle_reward and tag in rb_evals:
                                r_step = 0.25 * rb_evals[tag]
                            else:
                                r_step = 0.25 * battle_reward(reports.get(tag, {}), cid)
                        rec.append(r_step)
                    path[-1][-1] += score
                    paths.append(path)
                del active[seed]
            except Exception as exc:
                raise RuntimeError(f"V3 rollout error seed={seed} player={player} steps={len(path)}") from exc

        for key, group in groups.items():
            features = [f for _, f in group]
            answers = choose(controllers[key], features, deterministic or key[1] in legacy)
            for (seed, f), (idx, logp, value) in zip(group, answers, strict=True):
                active[seed][-1] = int(idx)
                if key == player:
                    active[seed][2].append([f, int(idx), float(logp), float(value)])

    return paths, dict(stats)
