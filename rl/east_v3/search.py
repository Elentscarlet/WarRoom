"""Equilibrium search for Planning & Oil Bidding (order-bid factorized piKL-Hedge).

Pure Python + NumPy (zero PyTorch dependency).
Strict invariants:
  - Never reads opponent's hidden `planning_orders` or `planning_bids`.
  - Never mutates Python's global `random` state (uses local deterministic RNG keyed on state).
  - Returns deterministic output for identical `(state, last_opp_bid)`.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import replace
from functools import lru_cache
import hashlib
from math import exp, log, tanh
from pathlib import Path
import random
from typing import Mapping

import numpy as np

from server.warroom_server.ai.decision import Decision
from server.warroom_server.game.combat_session import _side_of
from server.warroom_server.game.engine import GameEngine
from server.warroom_server.game.models import UnitType
from server.warroom_server.game.movement import PinChoiceRequired, RouteChoiceRequired
from server.warroom_server.game.phases import Phase

from .combat_solver import (
    ExpectedPostCombat,
    UNIT_VALUE,
    choose_pin_leave,
    expected_resolve_all_conflicts,
)
from .env import (
    ADJ,
    CAP,
    IDS,
    INDEX,
    LAND_GRAPH,
    OTHER,
    SIDE,
    TROOPS,
    _empty_draft,
    legal_destinations_for_unit,
    planning_steps,
)
from .front import GROUND, PRIOR_SCALE, build_value, stack_composition_score


# ---------------------------------------------------------------------------
# Pure-NumPy full-weight loader (including Critic) & continuous graph encoder
# ---------------------------------------------------------------------------

def _linear(a: np.ndarray, w: dict[str, np.ndarray], k: str) -> np.ndarray:
    return a @ w[k + ".weight"].T + w[k + ".bias"]


def _silu(a: np.ndarray) -> np.ndarray:
    return a / (1.0 + np.exp(-np.clip(a, -40.0, 40.0)))


def _gnn_encode(w: dict[str, np.ndarray], x: np.ndarray) -> np.ndarray:
    adj = w["adj"]
    h = _linear(x, w, "embed")
    for i in range(3):
        p = f"layers.{i}."
        z = _linear(np.concatenate([h, adj @ h], 1), w, p + "0")
        z = (z - z.mean(1, keepdims=True)) / np.sqrt(z.var(1, keepdims=True) + 1e-5)
        h = h + _silu(z * w[p + "1.weight"] + w[p + "1.bias"])
    return h


def numpy_policy_logits(w: dict[str, np.ndarray], f) -> np.ndarray:
    """Compute masked policy logits matching `inference.numpy_predict` exactly."""
    level, x, actions, target, _, _ = f
    h = _gnn_encode(w, x)
    ctx = np.broadcast_to(h.mean(0), (len(actions), h.shape[1]))
    z2 = np.concatenate([ctx, target @ h, actions], 1)
    if "policy_heads.0.0.weight" in w:
        stage = int(actions[0, :3].argmax())
        head_p = f"policy_heads.{stage}."
    else:
        head_p = "policy."
    scores = _linear(_silu(_linear(z2, w, head_p + "0")), w, head_p + "2").reshape(-1)
    if level in ("strategy", "production"):
        scores = scores + PRIOR_SCALE * actions[:, -1]
    return scores.astype(np.float64)


def numpy_critic_value(w: dict[str, np.ndarray], x: np.ndarray) -> float:
    """Evaluate board state value using the trained GNN critic in pure NumPy."""
    if "critic.0.weight" not in w:
        return 0.0
    h = _gnn_encode(w, x)
    global_ctx = h.mean(0)
    # Neutral board-wide focus matching Agent.forward when all tiles are equally attended
    z = np.concatenate([global_ctx, global_ctx], 0)
    val = _linear(_silu(_linear(z, w, "critic.0")), w, "critic.2").reshape(-1)[0]
    return float(val)


@lru_cache(maxsize=4)
def load_team_full(path: str | Path, cid: str) -> dict[str, dict[str, np.ndarray]]:
    """Load all network weights including `critic.*` for `cid` from an NPZ archive."""
    if cid not in ("GER", "SOV"):
        raise ValueError("Unsupported country")
    team: dict[str, dict[str, np.ndarray]] = {}
    with np.load(path, allow_pickle=False) as archive:
        for level in ("strategy", "battle", "production"):
            prefix = f"{level}_{cid}/"
            weights = {
                key[len(prefix):]: archive[key]
                for key in archive.files
                if key.startswith(prefix)
            }
            if not np.array_equal(weights["adj"], ADJ):
                raise ValueError("Eastern Front map mismatch")
            team[level] = weights
    return team


@lru_cache(maxsize=4)
def _default_team_full(cid: str, v32: bool = True) -> dict[str, dict[str, np.ndarray]]:
    filename = "v32_best.npz" if v32 else "v31_best.npz"
    return load_team_full(str(Path(__file__).with_name(filename)), cid)


def graph_continuous(
    state,
    cid: str,
    *,
    expected_strength: Mapping[tuple[str, str], Mapping[str, float]] | None = None,
    expected_owners: Mapping[str, Mapping[str, float]] | None = None,
    stress_delta: Mapping[str, float] | None = None,
    draft: dict | None = None,
    last_opp_bid: int = -1,
    max_orders: int = 9,
) -> np.ndarray:
    """Same 39-dim node feature layout as `env.graph`, accepting continuous expected values."""
    foe = OTHER[cid]
    own, opp = state.countries[cid], state.countries[foe]
    strength: dict[tuple[str, str], Mapping[str, float]]
    if expected_strength is not None:
        strength = expected_strength
    else:
        tmp: dict[tuple[str, str], Counter] = defaultdict(Counter)
        for (country, _), u in state.units.items():
            tmp[country, u.tile_id].update(u.strength)
        strength = tmp

    sd = stress_delta or {}
    dr = draft or _empty_draft()
    sel_uid = dr.get("selected_uid")
    sel_tile = state.units[cid, sel_uid].tile_id if (sel_uid and (cid, sel_uid) in state.units) else ""
    step_frac = len(dr["orders"]) / max(1, max_orders)

    own_cap, foe_cap = CAP[cid], CAP[foe]
    own_tiles = set(own.tile_ids)
    opp_tiles = set(opp.tile_ids)
    common = [
        min(2.0, state.round_state.round_number / 30.0),
        float(cid == "GER"),
        (own.stress + float(sd.get(cid, 0.0))) / 20.0,
        (opp.stress + float(sd.get(foe, 0.0))) / 20.0,
        own.stockpile.oil / 10.0,
        opp.stockpile.oil / 10.0,
    ]
    rows = []
    for tid in IDS:
        t = state.tiles[tid]
        if expected_owners is not None and tid in expected_owners:
            ow_map = expected_owners[tid]
            p_own = float(ow_map.get(cid, 0.0))
            p_opp = float(ow_map.get(foe, 0.0))
        else:
            p_own = float(tid in own_tiles)
            p_opp = float(tid in opp_tiles)
        row = common + [
            p_own,
            p_opp,
            float(t.is_capital),
            float(t.in_conflict) if expected_strength is None else 0.0,
            t.victory_points / 5.0,
            t.production_unit_limit / 5.0,
            float(t.is_sea),
            t.bomb_tokens / 4.0,
            float(tid == own_cap),
            float(tid == foe_cap),
        ]
        s_own = strength.get((cid, tid), {})
        s_opp = strength.get((foe, tid), {})
        row.extend(float(s_own.get(tr, 0.0)) / 5.0 for tr in TROOPS)
        row.extend(float(s_opp.get(tr, 0.0)) / 5.0 for tr in TROOPS)
        row.extend([
            float(tid == sel_tile),
            dr["out_army"][tid] / 8.0,
            dr["in_army"][tid] / 8.0,
            dr["in_air"][tid] / 6.0,
            step_frac if last_opp_bid < 0 else (last_opp_bid / 6.0),
        ])
        rows.append(row)
    return np.asarray(rows, dtype=np.float32)


# ---------------------------------------------------------------------------
# Strict hidden-information sanitization & deterministic hashing
# ---------------------------------------------------------------------------

def sanitize_state(state, cid: str):
    """Strip opponent's hidden planning orders/bids so zero leakage can occur."""
    if state.round_state.phase == Phase.PLANNING:
        own_orders = {cid: list(state.planning_orders[cid])} if cid in state.planning_orders else {}
        own_bids = {cid: state.planning_bids[cid]} if cid in state.planning_bids else {}
        return replace(
            state,
            planning_orders=own_orders,
            planning_bids=own_bids,
            turn_order_picker_queue=(),
        )
    return state


def state_hash_seed(state, cid: str, extra: str = "") -> int:
    """Compute a deterministic integer seed from public board state only."""
    h = hashlib.blake2b(digest_size=8)
    h.update(f"{state.round_state.round_number}:{state.round_state.phase.name}:{cid}:{extra}".encode())
    for c in sorted(state.countries):
        co = state.countries[c]
        h.update(f"|{c}:{co.stress}:{co.stockpile.oil},{co.stockpile.iron},{co.stockpile.osr}".encode())
        h.update(",".join(sorted(co.tile_ids)).encode())
    for (ow, uid) in sorted(state.units):
        u = state.units[(ow, uid)]
        st_s = ",".join(f"{k}{v}" for k, v in sorted(u.strength.items()))
        h.update(f";{ow}:{uid}@{u.tile_id}:{st_s}".encode())
    return int.from_bytes(h.digest(), "big")


# ---------------------------------------------------------------------------
# Hybrid continuous post-combat board evaluator
# ---------------------------------------------------------------------------

def evaluate_expected_state(
    state,
    cid: str,
    post: ExpectedPostCombat,
    *,
    w_critic: float = 0.25,
    team_own: dict[str, dict[str, np.ndarray]] | None = None,
    team_opp: dict[str, dict[str, np.ndarray]] | None = None,
) -> float:
    """Evaluate a post-movement + expected-combat board from `cid`'s perspective."""
    foe = OTHER[cid]
    own_cap, foe_cap = CAP[cid], CAP[foe]

    # 1. Expected VP differential & income differential
    vp_diff = 0.0
    inc_diff = 0.0
    for tid, ow_map in post.expected_owners.items():
        tile = state.tiles.get(tid)
        if tile is None or tile.is_sea:
            continue
        p_diff = float(ow_map.get(cid, 0.0)) - float(ow_map.get(foe, 0.0))
        if abs(p_diff) <= 1e-9:
            continue
        vp_diff += p_diff * float(tile.victory_points)
        bp = tile.base_production
        inc_val = 1.2 * bp.oil + 0.8 * bp.iron + 0.6 * bp.osr + 0.4 * (tile.production_unit_limit if tile.can_produce_units else 0)
        inc_diff += p_diff * inc_val

    # 2. Expected surviving unit value + pending deployments differential
    unit_diff = 0.0
    ground_by_tile: dict[tuple[str, str], dict[str, float]] = {}
    for (owner, tid), smap in post.expected_strength.items():
        if owner not in (cid, foe):
            continue
        sign = 1.0 if owner == cid else -1.0
        val = sum(UNIT_VALUE.get(tr, 1.0) * cnt for tr, cnt in smap.items())
        unit_diff += sign * val
        if not state.tiles[tid].is_sea:
            g = {k: float(smap.get(k, 0.0)) for k in GROUND if smap.get(k, 0.0) > 1e-6}
            if g:
                ground_by_tile[(owner, tid)] = g

    for owner, sign in ((cid, 1.0), (foe, -1.0)):
        for tid, bmap in post.expected_builds.get(owner, {}).items():
            # Credit build to whoever is expected to own the tile after combat!
            p_own = float(post.expected_owners.get(tid, {}).get(cid, 0.0))
            p_foe = float(post.expected_owners.get(tid, {}).get(foe, 0.0))
            b_val = sum(UNIT_VALUE.get(k, 1.0) * v for k, v in bmap.items())
            if owner == cid:
                # If enemy captures it, swing is -b_val instead of +b_val
                unit_diff += b_val * (p_own - p_foe) if (p_own + p_foe > 0) else b_val
            else:
                unit_diff += b_val * (p_own - p_foe) if (p_own + p_foe > 0) else -b_val

    # 3. Capital control & immediate danger
    def _cap_score(country: str) -> float:
        cap = CAP[country]
        opp_c = OTHER[country]
        p_hold = float(post.expected_owners.get(cap, {}).get(country, 0.0))
        if p_hold <= 0.01:
            return -14.0  # capital lost!
        defenders = sum(ground_by_tile.get((country, cap), {}).values())
        adj_threat = 0.0
        for nb in LAND_GRAPH.get(cap, ()):
            en_nb = sum(ground_by_tile.get((opp_c, nb), {}).values())
            my_nb = sum(ground_by_tile.get((country, nb), {}).values())
            adj_threat += max(0.0, en_nb - my_nb)
        en_on_cap = sum(ground_by_tile.get((opp_c, cap), {}).values())
        threat = en_on_cap + adj_threat
        risk = max(0.0, threat - defenders) / max(1.0, threat) if threat > 0.5 else 0.0
        return (p_hold - 1.0) * 14.0 - 2.6 * risk

    cap_diff = _cap_score(cid) - _cap_score(foe)

    # 4. Combined-arms stack quality differential (rewards 3-color & 1+1+N)
    def _ca_score(country: str) -> float:
        scores = []
        for (ow, _), g in ground_by_tile.items():
            if ow == country and sum(g.values()) >= 2.5:
                rounded = {k: round(v) for k, v in g.items()}
                scores.append(stack_composition_score(rounded))
        return sum(scores) / len(scores) if scores else 0.0

    ca_diff = _ca_score(cid) - _ca_score(foe)

    # 5. Stress differential
    stress_diff = (
        (state.countries[foe].stress + post.expected_stress_delta.get(foe, 0.0))
        - (state.countries[cid].stress + post.expected_stress_delta.get(cid, 0.0))
    )

    heuristic = (
        0.55 * vp_diff
        + 0.28 * unit_diff
        + 0.22 * inc_diff
        + 0.90 * cap_diff
        + 0.25 * ca_diff
        + 0.14 * stress_diff
    )

    # 6. Anti-symmetric RL Critic correction (optional, calibrated via w_critic)
    if w_critic > 1e-6:
        t_own = team_own or _default_team_full(cid, True)
        t_opp = team_opp or _default_team_full(foe, True)
        x_own = graph_continuous(
            state, cid,
            expected_strength=post.expected_strength,
            expected_owners=post.expected_owners,
            stress_delta=post.expected_stress_delta,
        )
        x_opp = graph_continuous(
            state, foe,
            expected_strength=post.expected_strength,
            expected_owners=post.expected_owners,
            stress_delta=post.expected_stress_delta,
        )
        v_own = numpy_critic_value(t_own["strategy"], x_own)
        v_opp = numpy_critic_value(t_opp["strategy"], x_opp)
        critic_term = 0.5 * (v_own - v_opp)
        heuristic += w_critic * tanh(critic_term) * 4.0

    return float(heuristic)


# ---------------------------------------------------------------------------
# Fast movement simulation helper (used inside equilibrium rollouts)
# ---------------------------------------------------------------------------

def _execute_orders_fast(
    state,
    cid: str,
    orders: list[dict],
    *,
    skip_bad_attacks: bool = False,
) -> tuple[object, list[dict]]:
    """Apply a country's planning orders onto a cloned movement state quickly."""
    eng = GameEngine(state)
    actor = state.round_state.officers.scheduler
    foe = OTHER[cid]

    # Pre-set planning orders for this country only and enter MOVEMENT safely
    for idx in range(len(orders)):
        if eng.state.game_winner or eng.state.round_state.phase != Phase.MOVEMENT:
            break
        if eng.state.turn_order[eng.state.movement_turn_index] != cid:
            break
        order = orders[idx]
        uid = str(order.get("unit_id", ""))
        dst = str(order.get("to_tile_id", ""))
        unit = eng.state.units.get((cid, uid))
        if unit is None or unit.used or dst not in eng.state.tiles:
            eng.skip_movement_order(actor, cid, idx)
            continue

        # Fast sanity skip for 2nd mover if destination is now overwhelmingly defended
        if skip_bad_attacks and unit.unit_type == UnitType.ARMY and dst in eng.state.countries[foe].tile_ids:
            en_army = sum(
                sum(u.strength.values())
                for (ow, _), u in eng.state.units.items()
                if ow == foe and u.tile_id == dst and u.unit_type == UnitType.ARMY
            )
            my_already = sum(
                sum(u.strength.values())
                for (ow, _), u in eng.state.units.items()
                if ow == cid and u.tile_id == dst and u.unit_type == UnitType.ARMY
            )
            my_size = sum(unit.strength.values())
            if en_army >= 3 and (my_already + my_size) * 1.9 < en_army:
                # Only skip if dst isn't enemy capital
                if not eng.state.tiles[dst].is_capital:
                    eng.skip_movement_order(actor, cid, idx)
                    continue

        choices: dict[str, dict[str, int]] = {}
        chosen_path: list[str] | None = None
        moved = False
        for _ in range(8):
            try:
                eng.execute_movement_order(actor, cid, idx, leave_by_tile=choices, path=chosen_path)
                moved = True
                break
            except RouteChoiceRequired as exc:
                opts = exc.info.get("options") or []
                if not opts or chosen_path is not None:
                    break
                best_opt = min(opts, key=lambda o: (int(o.get("enemy_ships", 0)), str(o.get("mid_tile_id", ""))))
                chosen_path = list(best_opt["path"])
            except PinChoiceRequired as exc:
                info = exc.info
                src_tid = info["tile_id"]
                if src_tid in choices:
                    break
                src_own_other: Counter = Counter()
                src_en: Counter = Counter()
                dst_own: Counter = Counter()
                dst_en: Counter = Counter()
                for (ow, ouid), ou in eng.state.units.items():
                    if ou.unit_type != unit.unit_type:
                        continue
                    if ou.tile_id == src_tid:
                        if ow == cid and ouid != uid:
                            src_own_other.update(ou.strength)
                        elif ow == foe:
                            src_en.update(ou.strength)
                    elif ou.tile_id == dst:
                        if ow == cid:
                            dst_own.update(ou.strength)
                        elif ow == foe:
                            dst_en.update(ou.strength)
                choices[src_tid] = choose_pin_leave(
                    info["strength"], info["must_leave"],
                    src_own_other, src_en, dst_own, dst_en,
                )
            except ValueError:
                break
        if not moved:
            if eng.state.round_state.phase == Phase.MOVEMENT and eng.state.turn_order[eng.state.movement_turn_index] == cid:
                eng.skip_movement_order(actor, cid, idx)

    return eng.state, orders


def simulate_order_pair(
    base_state,
    first_cid: str,
    second_cid: str,
    orders_first: list[dict],
    orders_second: list[dict],
    *,
    eval_cid: str,
    solver_cache: dict | None = None,
    w_critic: float = 0.25,
    team_own: dict | None = None,
    team_opp: dict | None = None,
) -> float:
    """Simulate a `(first_cid, second_cid)` turn-order pair through expected combat."""
    st_clean = replace(
        base_state,
        round_state=replace(base_state.round_state, phase=Phase.MOVEMENT),
        turn_order=(first_cid, second_cid),
        planning_orders={first_cid: list(orders_first), second_cid: list(orders_second)},
        planning_bids={first_cid: 0, second_cid: 0},
        turn_order_picker_queue=(),
        movement_order_states={
            first_cid: tuple("pending" for _ in orders_first),
            second_cid: tuple("pending" for _ in orders_second),
        },
        movement_turn_index=0,
        movement_log=(),
        neutral_choice={},
    )
    if not orders_first and not orders_second:
        post = expected_resolve_all_conflicts(st_clean, solver_cache=solver_cache, fast=True)
        return evaluate_expected_state(
            st_clean, eval_cid, post, w_critic=w_critic, team_own=team_own, team_opp=team_opp
        )

    st1 = st_clean
    if orders_first:
        st1, _ = _execute_orders_fast(st1, first_cid, orders_first, skip_bad_attacks=False)
    # Advance to second mover if still in MOVEMENT
    st2 = st1
    if st2.round_state.phase == Phase.MOVEMENT and orders_second:
        if st2.turn_order[st2.movement_turn_index] == second_cid:
            st2, _ = _execute_orders_fast(st2, second_cid, orders_second, skip_bad_attacks=True)

    # Ensure conflict markers are updated before expected combat
    from server.warroom_server.game.movement import update_conflict_markers
    tiles = update_conflict_markers(st2.tiles, st2.units, st2.countries, pact_active=st2.pact_active)
    st_eval = replace(st2, tiles=tiles)
    post = expected_resolve_all_conflicts(st_eval, solver_cache=solver_cache, fast=True)
    return evaluate_expected_state(
        st_eval, eval_cid, post, w_critic=w_critic, team_own=team_own, team_opp=team_opp
    )


# ---------------------------------------------------------------------------
# RL-guided candidate plan generation
# ---------------------------------------------------------------------------

def _softmax(logits: np.ndarray, temp: float = 1.0) -> np.ndarray:
    scaled = logits / max(1e-6, temp)
    scaled = scaled - np.max(scaled)
    ex = np.exp(np.clip(scaled, -50.0, 50.0))
    return ex / max(float(ex.sum()), 1e-12)


def _orders_signature(orders: list[dict]) -> tuple:
    return tuple((o["unit_id"], o["to_tile_id"]) for o in orders)


def generate_candidate_plans(
    state,
    cid: str,
    last_opp_bid: int = -1,
    *,
    max_plans: int = 5,
    team: dict[str, dict[str, np.ndarray]] | None = None,
    seed: int | None = None,
) -> tuple[list[dict], list[float], dict[int, float]]:
    """Generate diverse legal planning candidates guided by the RL strategy policy.

    Returns `(plans, log_priors, bid_probs_from_primary)`:
      - `plans[0]` is always the exact deterministic argmax of `strategy_{cid}` (base V3.2).
      - Additional plans come from deterministic temperature sampling & tactical bias variants.
    """
    clean_state = sanitize_state(state, cid)
    t_weights = (team or _default_team_full(cid, True))["strategy"]
    d = Decision(clean_state, cid)
    rng = random.Random(state_hash_seed(clean_state, cid, f"cand:{last_opp_bid}") if seed is None else seed)

    plans: list[dict] = []
    log_priors: list[float] = []
    seen: set[tuple] = set()
    primary_bid_probs: dict[int, float] = {0: 1.0}

    # Precompute exact legal destinations ONCE across all candidate rollouts
    pre_legal: dict[str, list] = {}
    for (owner, uid), u in sorted(clean_state.units.items()):
        if owner != cid or sum(u.strength.values()) <= 0:
            continue
        dests = legal_destinations_for_unit(clean_state, cid, uid)
        if dests:
            pre_legal[uid] = dests

    def _run_once(mode: str, temp: float = 1.0) -> None:
        steps = planning_steps(d, last_opp_bid, v32=True, precomputed_legal=pre_legal)
        action = None
        total_lp = 0.0
        bid_probs_local: dict[int, float] | None = None
        while True:
            try:
                _, features = steps.send(action)
            except StopIteration as done:
                plan = done.value
                sig = _orders_signature(plan["orders"])
                if sig not in seen:
                    seen.add(sig)
                    plans.append(plan)
                    log_priors.append(total_lp)
                if mode == "argmax" and bid_probs_local is not None:
                    primary_bid_probs.clear()
                    primary_bid_probs.update(bid_probs_local)
                return
            logits = numpy_policy_logits(t_weights, features)
            probs = _softmax(logits, temp=1.0)
            stage = int(features[2][0, :3].argmax())
            if stage == 2:
                # Capture bid distribution and keep candidate generation centered on orders
                if mode == "argmax":
                    bid_probs_local = {b: float(p) for b, p in enumerate(probs)}
                action = int(np.argmax(logits))
                continue

            if mode == "argmax":
                action = int(np.argmax(logits))
            elif mode == "sample":
                sp = _softmax(logits, temp=temp)
                # Top-k nucleus restriction for quality
                order = np.argsort(-sp)
                top = order[: min(4, len(order))]
                tp = sp[top] / max(float(sp[top].sum()), 1e-12)
                r = rng.random()
                acc = 0.0
                action = int(top[0])
                for idx_c, pc in zip(top, tp):
                    acc += float(pc)
                    if r <= acc:
                        action = int(idx_c)
                        break
            elif mode == "aggressive":
                adj_l = logits.copy()
                if stage == 1:
                    # Boost attacking enemy tiles & enemy capital
                    adj_l += 1.4 * features[2][:, 4] + 2.2 * features[2][:, 7]
                elif stage == 0:
                    # Slightly discourage early STOP
                    adj_l[0] -= 1.8
                action = int(np.argmax(adj_l))
            elif mode == "defensive":
                adj_l = logits.copy()
                if stage == 1:
                    # Boost own tiles & own capital reinforcement
                    adj_l += 1.2 * features[2][:, 5] + 1.8 * features[2][:, 8]
                action = int(np.argmax(adj_l))
            else:
                action = int(np.argmax(logits))

            total_lp += float(log(max(probs[action], 1e-9)))

    _run_once("argmax")
    if len(plans) < max_plans:
        _run_once("aggressive")
    if len(plans) < max_plans:
        _run_once("defensive")
    attempts = 0
    while len(plans) < max_plans and attempts < max_plans * 3:
        temp = 0.85 + 0.35 * (attempts % 3)
        _run_once("sample", temp=temp)
        attempts += 1

    return plans, log_priors, primary_bid_probs


# ---------------------------------------------------------------------------
# KL-regularized zero-sum equilibrium solver (piKL-Hedge)
# ---------------------------------------------------------------------------

def solve_pikl_zero_sum(
    payoff_matrix: np.ndarray,
    prior_row: np.ndarray,
    prior_col: np.ndarray,
    *,
    tau: float = 0.12,
    iters: int = 80,
) -> tuple[np.ndarray, np.ndarray, float]:
    """Solve KL-regularized zero-sum equilibrium anchored to RL priors.

    Row maximizes: `p^T M q - tau * KL(p || prior_row)`
    Col minimizes: `p^T M q + tau * KL(q || prior_col)`
    """
    m = np.asarray(payoff_matrix, dtype=np.float64)
    n_r, n_c = m.shape
    pr0 = np.clip(np.asarray(prior_row, dtype=np.float64), 1e-9, None)
    pr0 /= pr0.sum()
    pc0 = np.clip(np.asarray(prior_col, dtype=np.float64), 1e-9, None)
    pc0 /= pc0.sum()

    log_pr0 = np.log(pr0)
    log_pc0 = np.log(pc0)

    if tau <= 1e-6:
        from .combat_solver import solve_zero_sum_game
        return solve_zero_sum_game(m, iters=max(iters, 200))

    # Scale step size inversely to matrix range for rock-solid convergence
    spread = float(np.max(m) - np.min(m))
    scale = max(0.5, spread)
    eff_tau = tau * scale

    p_r = pr0.copy()
    p_c = pc0.copy()
    sum_r = np.zeros(n_r, dtype=np.float64)
    sum_c = np.zeros(n_c, dtype=np.float64)

    # Mirror descent / damped best-response towards KL-regularized fixed point
    alpha = 0.25
    for t in range(1, iters + 1):
        ev_r = m @ p_c
        br_r_log = log_pr0 + ev_r / eff_tau
        br_r_log -= br_r_log.max()
        br_r = np.exp(np.clip(br_r_log, -50.0, 50.0))
        br_r /= br_r.sum()

        ev_c = p_r @ m  # col minimizes
        br_c_log = log_pc0 - ev_c / eff_tau
        br_c_log -= br_c_log.max()
        br_c = np.exp(np.clip(br_c_log, -50.0, 50.0))
        br_c /= br_c.sum()

        p_r = (1.0 - alpha) * p_r + alpha * br_r
        p_c = (1.0 - alpha) * p_c + alpha * br_c
        if t > iters // 4:
            sum_r += p_r
            sum_c += p_c

    out_r = sum_r / max(sum_r.sum(), 1e-12)
    out_c = sum_c / max(sum_c.sum(), 1e-12)
    val = float(out_r @ m @ out_c)
    return out_r, out_c, val


def _oil_opportunity_cost(state, cid: str, bid: int) -> float:
    """Estimate marginal future economic/military cost of spending `bid` oil on initiative."""
    if bid <= 0:
        return 0.0
    sp = state.countries[cid].stockpile
    oil = sp.oil
    # Base oil cost per unit; spikes when bidding eats into armor/air buildable oil!
    buildable_oil = min(oil, sp.iron // 2, sp.osr)
    cost = 0.0
    for k in range(1, bid + 1):
        rem_after = oil - k
        if rem_after < 0:
            cost += 100.0
        elif rem_after < buildable_oil:
            # Stealing oil directly from an armor/air build
            cost += 0.48
        elif rem_after == 0:
            cost += 0.35
        else:
            cost += 0.22
    return cost


def _candidate_bids(max_bid: int, rl_top_bid: int, last_opp_bid: int, max_choices: int = 4) -> list[int]:
    if max_bid <= 0:
        return [0]
    pool = [0, 1, 2, 3, rl_top_bid]
    if last_opp_bid >= 0:
        pool.append(last_opp_bid + 1)
    unique = sorted({max(0, min(max_bid, int(b))) for b in pool})
    if len(unique) <= max_choices:
        return unique
    # Prioritize 0, rl_top_bid, last_opp_bid+1, then lowest remaining
    must = {0, max(0, min(max_bid, rl_top_bid))}
    if 0 <= last_opp_bid + 1 <= max_bid:
        must.add(last_opp_bid + 1)
    chosen = sorted(must)
    for b in unique:
        if len(chosen) >= max_choices:
            break
        if b not in chosen:
            chosen.append(b)
    return sorted(chosen)


# ---------------------------------------------------------------------------
# Factorized Planning & Bidding Equilibrium Search Entry Point
# ---------------------------------------------------------------------------

def equilibrium_plan(
    state,
    cid: str,
    last_opp_bid: int = -1,
    *,
    k_own: int = 4,
    k_opp: int = 3,
    kl_tau: float = 0.14,
    w_critic: float = 0.25,
    team_own: dict[str, dict[str, np.ndarray]] | None = None,
    team_opp: dict[str, dict[str, np.ndarray]] | None = None,
    return_info: bool = False,
) -> dict:
    """Compute equilibrium `(oil_bid, orders)` via order-bid factorized piKL search.

    Only simulates `K_own * K_opp * 2` expected-combat rollouts (instead of `(K*B)^2`),
    sharing a single `solver_cache` across all payoff cells.
    """
    foe = OTHER[cid]
    clean_state = sanitize_state(state, cid)
    t_own = team_own or _default_team_full(cid, True)
    t_opp = team_opp or _default_team_full(foe, True)

    own_plans, own_lps, own_bid_probs = generate_candidate_plans(
        clean_state, cid, last_opp_bid=last_opp_bid, max_plans=k_own, team=t_own
    )
    # Generate opponent's candidate plans using only public information
    opp_clean = sanitize_state(clean_state, foe)
    opp_plans, opp_lps, opp_bid_probs = generate_candidate_plans(
        opp_clean, foe, last_opp_bid=-1, max_plans=k_opp, team=t_opp
    )

    own_max_bid = clean_state.countries[cid].stockpile.oil if clean_state.countries[cid].can_gain_oil else 0
    opp_max_bid = clean_state.countries[foe].stockpile.oil if clean_state.countries[foe].can_gain_oil else 0
    own_rl_bid = own_plans[0]["oil_bid"] if own_plans else 0
    opp_rl_bid = opp_plans[0]["oil_bid"] if opp_plans else 0

    own_bids = _candidate_bids(own_max_bid, own_rl_bid, last_opp_bid, max_choices=4)
    opp_bids = _candidate_bids(opp_max_bid, opp_rl_bid, -1, max_choices=4)

    n_o, n_e = len(own_plans), len(opp_plans)
    v_first = np.zeros((n_o, n_e), dtype=np.float64)
    v_second = np.zeros((n_o, n_e), dtype=np.float64)
    solver_cache: dict = {}

    for i, op in enumerate(own_plans):
        for j, ep in enumerate(opp_plans):
            v_first[i, j] = simulate_order_pair(
                clean_state, cid, foe, op["orders"], ep["orders"],
                eval_cid=cid, solver_cache=solver_cache,
                w_critic=w_critic, team_own=t_own, team_opp=t_opp,
            )
            v_second[i, j] = simulate_order_pair(
                clean_state, foe, cid, ep["orders"], op["orders"],
                eval_cid=cid, solver_cache=solver_cache,
                w_critic=w_critic, team_own=t_own, team_opp=t_opp,
            )

    # Expand factorized (order, bid) payoff matrix M
    b_o, b_e = len(own_bids), len(opp_bids)
    n_rows = n_o * b_o
    n_cols = n_e * b_e
    mat = np.zeros((n_rows, n_cols), dtype=np.float64)

    own_oil_costs = [_oil_opportunity_cost(clean_state, cid, b) for b in own_bids]
    opp_oil_costs = [_oil_opportunity_cost(clean_state, foe, b) for b in opp_bids]

    for i in range(n_o):
        for bi, b1 in enumerate(own_bids):
            r = i * b_o + bi
            c1 = own_oil_costs[bi]
            for j in range(n_e):
                vf = v_first[i, j]
                vs = v_second[i, j]
                v_win = max(vf, vs)
                v_lose = min(vf, vs)
                v_tie = 0.5 * (vf + vs)
                for bj, b2 in enumerate(opp_bids):
                    col = j * b_e + bj
                    if b1 > b2:
                        val = v_win
                    elif b1 < b2:
                        val = v_lose
                    else:
                        val = v_tie
                    mat[r, col] = val - c1 + opp_oil_costs[bj]

    # Build RL-anchored product priors
    def _order_prior(lps: list[float]) -> np.ndarray:
        arr = np.asarray(lps, dtype=np.float64)
        # Temper raw sequence log-probs so longer plans aren't crushed
        arr = arr / 2.5
        arr -= arr.max()
        p = np.exp(np.clip(arr, -20.0, 0.0))
        return p / max(float(p.sum()), 1e-12)

    def _bid_prior(bids: list[int], bp_map: dict[int, float], rl_bid: int) -> np.ndarray:
        p = np.array([max(bp_map.get(b, 0.02), 0.02) for b in bids], dtype=np.float64)
        if rl_bid in bids:
            p[bids.index(rl_bid)] += 0.25
        return p / max(float(p.sum()), 1e-12)

    pr_o = _order_prior(own_lps)
    pr_b = _bid_prior(own_bids, own_bid_probs, own_rl_bid)
    prior_row = np.outer(pr_o, pr_b).reshape(-1)

    pc_o = _order_prior(opp_lps)
    pc_b = _bid_prior(opp_bids, opp_bid_probs, opp_rl_bid)
    prior_col = np.outer(pc_o, pc_b).reshape(-1)

    p_r, p_c, eq_val = solve_pikl_zero_sum(mat, prior_row, prior_col, tau=kl_tau, iters=80)

    # Deterministic selection: pick (order, bid) maximizing expected payoff against opponent eq mix
    ev_r = mat @ p_c
    # Slight prior blend for stability when payoffs are nearly tied
    best_idx = max(range(n_rows), key=lambda r: (round(float(ev_r[r]), 5), float(p_r[r]), -r))
    best_i = best_idx // b_o
    best_bi = best_idx % b_o
    chosen = {"oil_bid": int(own_bids[best_bi]), "orders": list(own_plans[best_i]["orders"])}

    if return_info:
        return {
            "answer": chosen,
            "value": eq_val,
            "n_own_plans": n_o,
            "n_opp_plans": n_e,
            "own_bids": own_bids,
            "opp_bids": opp_bids,
            "chosen_plan_idx": best_i,
            "chosen_bid": own_bids[best_bi],
            "row_probs": p_r.tolist(),
            "col_probs": p_c.tolist(),
            "cache_size": len(solver_cache),
        }
    return chosen


# ---------------------------------------------------------------------------
# Turn-order slot picker (uses ONLY own submitted orders & public RL opp prior)
# ---------------------------------------------------------------------------

def choose_turn_order_slot(
    state,
    cid: str,
    *,
    w_critic: float = 0.25,
    team_own: dict[str, dict[str, np.ndarray]] | None = None,
    team_opp: dict[str, dict[str, np.ndarray]] | None = None,
) -> int:
    """Pick the optimal available turn-order slot without reading opponent's hidden orders."""
    open_slots = [i for i, slot in enumerate(state.turn_order) if slot is None]
    if not open_slots:
        return 0
    if len(open_slots) == 1:
        return open_slots[0]

    foe = OTHER[cid]
    # Strictly sanitize: read ONLY own submitted orders; never peek at foe's orders!
    own_orders = list(state.planning_orders.get(cid, []))
    clean_state = replace(
        state,
        planning_orders={cid: own_orders},
        planning_bids={cid: state.planning_bids.get(cid, 0)},
        turn_order_picker_queue=(),
    )
    t_own = team_own or _default_team_full(cid, True)
    t_opp = team_opp or _default_team_full(foe, True)
    opp_plans, opp_lps, _ = generate_candidate_plans(clean_state, foe, last_opp_bid=-1, max_plans=3, team=t_opp)

    if not opp_plans:
        return open_slots[0]

    arr = np.asarray(opp_lps, dtype=np.float64) / 2.5
    arr -= arr.max()
    weights = np.exp(np.clip(arr, -20.0, 0.0))
    weights /= max(float(weights.sum()), 1e-12)

    solver_cache: dict = {}
    val_first = 0.0
    val_second = 0.0
    for ep, w in zip(opp_plans, weights):
        val_first += float(w) * simulate_order_pair(
            clean_state, cid, foe, own_orders, ep["orders"],
            eval_cid=cid, solver_cache=solver_cache,
            w_critic=w_critic, team_own=t_own, team_opp=t_opp,
        )
        val_second += float(w) * simulate_order_pair(
            clean_state, foe, cid, ep["orders"], own_orders,
            eval_cid=cid, solver_cache=solver_cache,
            w_critic=w_critic, team_own=t_own, team_opp=t_opp,
        )

    # First slot in open_slots is going earlier (0), last is going later (1)
    if val_second > val_first + 1e-4:
        return max(open_slots)
    return min(open_slots)
