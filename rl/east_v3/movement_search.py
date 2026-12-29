"""Post-reveal movement execution search (Beam Search & UCT MCTS).

Pure Python + NumPy (zero PyTorch dependency).
Strict invariants:
  - When `cid` moves 1st (`movement_turn_index == 0`), opponent's `planning_orders`
    are strictly hidden and stripped before any search simulation.
  - When `cid` moves 2nd, opponent's moves have already been executed on the board,
    so expected combat evaluation is exact for the upcoming COMBAT phase.
  - Never mutates Python's global `random` state.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from math import log, sqrt
from typing import Any

from server.warroom_server.ai.manager import _LOW_TO_HIGH_TROOPS, _take
from server.warroom_server.game.engine import GameEngine
from server.warroom_server.game.models import UnitType
from server.warroom_server.game.movement import (
    PinChoiceRequired,
    RouteChoiceRequired,
    update_conflict_markers,
)
from server.warroom_server.game.phases import Phase

from .combat_solver import choose_pin_leave, expected_resolve_all_conflicts
from .env import OTHER
from .search import evaluate_expected_state


def _sanitize_movement_state(state, cid: str):
    """Ensure hidden opponent orders are never accessible during movement search."""
    own_orders = list(state.planning_orders.get(cid, []))
    return replace(
        state,
        planning_orders={cid: own_orders},
        planning_bids={},
        turn_order_picker_queue=(),
    )


def _pending_indices(state, cid: str) -> list[int]:
    order_states = state.movement_order_states.get(cid, ())
    return [i for i, st in enumerate(order_states) if st == "pending"]


def _is_my_turn(state, cid: str) -> bool:
    return (
        state.round_state.phase == Phase.MOVEMENT
        and 0 <= state.movement_turn_index < len(state.turn_order)
        and state.turn_order[state.movement_turn_index] == cid
    )


def _pin_leave_candidates(
    state,
    cid: str,
    uid: str,
    src_tid: str,
    dst_tid: str,
    strength: dict[str, int],
    must_leave: int,
) -> list[dict[str, int]]:
    """Generate up to 3 distinct smart pin-leave subsets (solver + greedy + reverse-color)."""
    foe = OTHER[cid]
    unit = state.units.get((cid, uid))
    utype = unit.unit_type if unit else UnitType.ARMY
    src_own_other: Counter = Counter()
    src_en: Counter = Counter()
    dst_own: Counter = Counter()
    dst_en: Counter = Counter()
    for (ow, ouid), ou in state.units.items():
        if ou.unit_type != utype:
            continue
        if ou.tile_id == src_tid:
            if ow == cid and ouid != uid:
                src_own_other.update(ou.strength)
            elif ow == foe:
                src_en.update(ou.strength)
        elif ou.tile_id == dst_tid:
            if ow == cid:
                dst_own.update(ou.strength)
            elif ow == foe:
                dst_en.update(ou.strength)

    cands: list[dict[str, int]] = []
    seen: set[tuple] = set()

    def _add(m: dict[str, int]) -> None:
        clean = {k: int(v) for k, v in m.items() if int(v) > 0}
        sig = tuple(sorted(clean.items()))
        if sig not in seen:
            seen.add(sig)
            cands.append(clean)

    _add(choose_pin_leave(strength, must_leave, src_own_other, src_en, dst_own, dst_en))
    _add(_take(strength, must_leave, _LOW_TO_HIGH_TROOPS))
    # Preserve 1 of each type for staying force if possible (defensive pin)
    if sum(src_en.values()) > 0:
        keep_one: dict[str, int] = {}
        rem = must_leave
        for tr in ("inf", "art", "arm"):
            if rem > 0 and strength.get(tr, 0) > 0:
                keep_one[tr] = 1
                rem -= 1
        for tr in _LOW_TO_HIGH_TROOPS:
            if rem <= 0:
                break
            avail = strength.get(tr, 0) - keep_one.get(tr, 0)
            if avail > 0:
                take = min(rem, avail)
                keep_one[tr] = keep_one.get(tr, 0) + take
                rem -= take
        if rem == 0:
            _add(keep_one)
    return cands[:3]


def _expand_order_actions(state, cid: str, order_idx: int) -> list[tuple[dict, Any]]:
    """Expand legal `(action_dict, next_state)` transitions for one pending order."""
    actor = state.round_state.officers.scheduler
    results: list[tuple[dict, Any]] = []

    # Action 1: skip (always legal)
    eng_skip = GameEngine(state)
    try:
        eng_skip.skip_movement_order(actor, cid, order_idx)
        skip_act = {"action": "skip", "order_index": order_idx, "leave_by_tile": {}, "path": None}
        results.append((skip_act, eng_skip.state))
    except ValueError:
        return results

    order = state.planning_orders[cid][order_idx]
    uid = str(order.get("unit_id", ""))
    dst = str(order.get("to_tile_id", ""))

    # BFS over PinChoiceRequired / RouteChoiceRequired prompts (bounded to avoid blowup)
    frontier: list[tuple[dict[str, dict[str, int]], list[str] | None]] = [({}, None)]
    exec_count = 0
    visited_cfg: set[tuple] = set()

    while frontier and exec_count < 3:
        leave_map, path = frontier.pop(0)
        cfg_key = (
            tuple(sorted((t, tuple(sorted(m.items()))) for t, m in leave_map.items())),
            tuple(path) if path is not None else None,
        )
        if cfg_key in visited_cfg:
            continue
        visited_cfg.add(cfg_key)

        eng = GameEngine(state)
        try:
            eng.execute_movement_order(actor, cid, order_idx, leave_by_tile=leave_map, path=path)
            # Handle neutral defender choice deterministically if triggered
            if eng.state.neutral_choice:
                opts = eng.state.neutral_choice.get("options") or []
                if opts:
                    eng.resolve_neutral_choice(opts[0])
            act = {
                "action": "exec",
                "order_index": order_idx,
                "leave_by_tile": {t: dict(m) for t, m in leave_map.items()},
                "path": list(path) if path is not None else None,
            }
            results.append((act, eng.state))
            exec_count += 1
        except RouteChoiceRequired as exc:
            opts = exc.info.get("options") or []
            opts_sorted = sorted(opts, key=lambda o: (int(o.get("enemy_ships", 0)), str(o.get("mid_tile_id", ""))))
            for opt in opts_sorted[:2]:
                frontier.append((leave_map, list(opt["path"])))
        except PinChoiceRequired as exc:
            info = exc.info
            src_tid = info["tile_id"]
            if src_tid in leave_map:
                continue
            pin_cands = _pin_leave_candidates(
                state, cid, uid, src_tid, dst, info["strength"], int(info["must_leave"])
            )
            for pc in pin_cands:
                nxt_map = dict(leave_map)
                nxt_map[src_tid] = pc
                frontier.append((nxt_map, path))
        except ValueError:
            continue

    return results


def _interacting_pending_indices(state, cid: str, pending: list[int]) -> list[int]:
    """Return subset of pending order indices worth branching over for ordering.

    Non-interacting orders commute, so we only branch ordering when two pending
    orders share a source tile, touch each other's destination/origin, or involve
    a contested/neutral tile.
    """
    if len(pending) <= 1:
        return pending
    orders = state.planning_orders.get(cid, [])
    by_src: Counter = Counter()
    dst_set: set[str] = set()
    src_set: set[str] = set()
    info: dict[int, tuple[str, str]] = {}
    for idx in pending:
        o = orders[idx]
        uid = str(o.get("unit_id", ""))
        dst = str(o.get("to_tile_id", ""))
        u = state.units.get((cid, uid))
        src = u.tile_id if u else ""
        info[idx] = (src, dst)
        if src:
            by_src[src] += 1
            src_set.add(src)
        if dst:
            dst_set.add(dst)

    interacting = [
        idx for idx in pending
        if by_src[info[idx][0]] > 1
        or info[idx][0] in dst_set
        or info[idx][1] in src_set
        or (info[idx][0] in state.tiles and state.tiles[info[idx][0]].in_conflict)
        or (info[idx][1] in state.tiles and state.tiles[info[idx][1]].neutral_garrison and not state.tiles[info[idx][1]].neutral_invaded)
    ]
    if interacting:
        # Cap branching factor to keep search fast
        return interacting[:4]
    return [pending[0]]


def _score_movement_state(
    state,
    cid: str,
    *,
    solver_cache: dict | None = None,
    w_critic: float = 0.25,
) -> float:
    tiles = update_conflict_markers(state.tiles, state.units, state.countries, pact_active=state.pact_active)
    st_eval = replace(state, tiles=tiles)
    post = expected_resolve_all_conflicts(st_eval, solver_cache=solver_cache, fast=True)
    return evaluate_expected_state(st_eval, cid, post, w_critic=w_critic)


# ---------------------------------------------------------------------------
# Beam Search (default: fast, deterministic, exact for interacting orders)
# ---------------------------------------------------------------------------

def plan_movement_beam(
    state,
    cid: str,
    *,
    beam_width: int = 6,
    w_critic: float = 0.25,
    solver_cache: dict | None = None,
) -> list[dict]:
    """Compute optimal remaining movement action sequence via Beam Search."""
    if not _is_my_turn(state, cid):
        return []
    clean = _sanitize_movement_state(state, cid)
    cache = solver_cache if solver_cache is not None else {}

    # Beam entries: (score, tie_seq, current_state, actions_taken)
    beam: list[tuple[float, tuple, Any, list[dict]]] = [
        (_score_movement_state(clean, cid, solver_cache=cache, w_critic=w_critic), (), clean, [])
    ]
    pending_count = len(_pending_indices(clean, cid))

    for _ in range(pending_count):
        next_beam: list[tuple[float, tuple, Any, list[dict]]] = []
        seen_states: set[tuple] = set()
        any_expanded = False

        for _sc, _tie, cur_st, seq in beam:
            if not _is_my_turn(cur_st, cid):
                next_beam.append((_sc, _tie, cur_st, seq))
                continue
            pend = _pending_indices(cur_st, cid)
            if not pend:
                next_beam.append((_sc, _tie, cur_st, seq))
                continue
            any_expanded = True
            cand_indices = _interacting_pending_indices(cur_st, cid, pend)
            for idx in cand_indices:
                for act, nxt_st in _expand_order_actions(cur_st, cid, idx):
                    # Deduplicate identical resulting board states
                    state_sig = (
                        cur_st.movement_order_states.get(cid, ()),
                        nxt_st.movement_order_states.get(cid, ()),
                        tuple(sorted((k, u.tile_id, tuple(sorted(u.strength.items())), u.used) for k, u in nxt_st.units.items())),
                    )
                    if state_sig in seen_states:
                        continue
                    seen_states.add(state_sig)
                    score = _score_movement_state(nxt_st, cid, solver_cache=cache, w_critic=w_critic)
                    tie = (*_tie, idx, 0 if act["action"] == "exec" else 1)
                    next_beam.append((score, tie, nxt_st, [*seq, act]))

        if not any_expanded or not next_beam:
            break
        # Keep top `beam_width` states deterministically (prefer exec over skip on ties)
        next_beam.sort(key=lambda item: (-round(item[0], 6), item[1]))
        beam = next_beam[:beam_width]

    if not beam:
        return []
    return beam[0][3]


# ---------------------------------------------------------------------------
# UCT MCTS alternative (uses expected-combat leaf evaluation, zero dice noise)
# ---------------------------------------------------------------------------

@dataclass
class _MCTSNode:
    state: Any
    action: dict | None = None
    parent: "_MCTSNode | None" = None
    children: list["_MCTSNode"] = None  # type: ignore
    untried: list[tuple[dict, Any]] = None  # type: ignore
    visits: int = 0
    value_sum: float = 0.0

    def __post_init__(self):
        if self.children is None:
            self.children = []


def plan_movement_mcts(
    state,
    cid: str,
    *,
    simulations: int = 48,
    c_puct: float = 1.4,
    w_critic: float = 0.25,
    solver_cache: dict | None = None,
) -> list[dict]:
    """Compute remaining movement action sequence via deterministic UCT MCTS."""
    if not _is_my_turn(state, cid):
        return []
    clean = _sanitize_movement_state(state, cid)
    cache = solver_cache if solver_cache is not None else {}

    root = _MCTSNode(state=clean)
    base_val = _score_movement_state(clean, cid, solver_cache=cache, w_critic=w_critic)

    def _populate_untried(node: _MCTSNode) -> list[tuple[dict, Any]]:
        if node.untried is not None:
            return node.untried
        if not _is_my_turn(node.state, cid):
            node.untried = []
            return node.untried
        pend = _pending_indices(node.state, cid)
        if not pend:
            node.untried = []
            return node.untried
        cand_indices = _interacting_pending_indices(node.state, cid, pend)
        exps: list[tuple[dict, Any]] = []
        for idx in cand_indices:
            exps.extend(_expand_order_actions(node.state, cid, idx))
        node.untried = exps
        return exps

    for _ in range(simulations):
        node = root
        # Selection
        while True:
            untried = _populate_untried(node)
            if untried or not node.children:
                break
            log_n = log(max(1, node.visits))
            node = max(
                node.children,
                key=lambda ch: (
                    (ch.value_sum / max(1, ch.visits))
                    + c_puct * sqrt(log_n / max(1, ch.visits))
                ),
            )
        # Expansion
        untried = _populate_untried(node)
        if untried:
            act, nxt_st = untried.pop(0)
            child = _MCTSNode(state=nxt_st, action=act, parent=node)
            node.children.append(child)
            node = child
        # Zero-variance expected rollout: greedy exec remaining pending orders
        leaf_st = node.state
        if _is_my_turn(leaf_st, cid):
            for _step in range(12):
                if not _is_my_turn(leaf_st, cid):
                    break
                pend = _pending_indices(leaf_st, cid)
                if not pend:
                    break
                exps = _expand_order_actions(leaf_st, cid, pend[0])
                # Prefer exec if available, else skip
                exec_exp = next((e for e in exps if e[0]["action"] == "exec"), None)
                leaf_st = (exec_exp or exps[0])[1] if exps else leaf_st
        # Normalize value delta around root for well-scaled UCT exploration
        val = _score_movement_state(leaf_st, cid, solver_cache=cache, w_critic=w_critic) - base_val
        # Backpropagate
        cur: _MCTSNode | None = node
        while cur is not None:
            cur.visits += 1
            cur.value_sum += val
            cur = cur.parent

    # Extract greedy best-visit/mean path
    seq: list[dict] = []
    cur = root
    while cur.children:
        best = max(cur.children, key=lambda ch: (ch.value_sum / max(1, ch.visits), ch.visits))
        if best.action is not None:
            seq.append(best.action)
        cur = best
    return seq


# ---------------------------------------------------------------------------
# Unified movement step entry point (with lightweight per-turn plan cache)
# ---------------------------------------------------------------------------

_PLAN_CACHE: dict[tuple, list[dict]] = {}


def next_movement_action(
    state,
    cid: str,
    *,
    method: str = "beam",
    beam_width: int = 6,
    mcts_sims: int = 48,
    w_critic: float = 0.25,
) -> dict | None:
    """Return the next optimal single movement action dict for `cid`.

    Caches the full sequence per `(match_id, round_number, cid, movement_turn_index)`
    while the cached pending order remains valid, so executing 9 orders only runs
    beam search once per movement turn.
    """
    if not _is_my_turn(state, cid):
        return None
    pend = _pending_indices(state, cid)
    if not pend:
        return None

    cache_key = (
        getattr(state, "match_id", ""),
        state.round_state.round_number,
        cid,
        state.movement_turn_index,
        tuple((o.get("unit_id"), o.get("to_tile_id")) for o in state.planning_orders.get(cid, [])),
    )
    cached_seq = _PLAN_CACHE.get(cache_key)
    if cached_seq:
        nxt = cached_seq[0]
        if nxt["order_index"] in pend:
            _PLAN_CACHE[cache_key] = cached_seq[1:]
            return nxt

    if method == "mcts":
        seq = plan_movement_mcts(state, cid, simulations=mcts_sims, w_critic=w_critic)
    else:
        seq = plan_movement_beam(state, cid, beam_width=beam_width, w_critic=w_critic)

    if not seq:
        return {"action": "exec", "order_index": pend[0], "leave_by_tile": {}, "path": None}

    if len(_PLAN_CACHE) > 32:
        _PLAN_CACHE.clear()
    _PLAN_CACHE[cache_key] = seq[1:]
    return seq[0]
