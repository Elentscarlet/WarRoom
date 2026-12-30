"""Belief-free planning from public board data, then search within our own movement turn."""

from collections import Counter, defaultdict
from dataclasses import replace
from itertools import product

import numpy as np

from rl.east_v3 import env as e
from rl.east_v3.front import _front_value, _power, _raid_value, build_value
from rl.east_v3.inference import numpy_embeddings, numpy_scores
from server.warroom_server.ai import manager
from server.warroom_server.game.movement import PinChoiceRequired, navy_round_trip_paths

from .micro import matches


def prob(x):
    p = np.exp(x - np.max(x))
    return p / p.sum()


def load(path):
    with np.load(path, allow_pickle=False) as archive:
        models = {}
        for cid in e.SIDE:
            models[cid] = {}
            for level in ("strategy", "production"):
                prefix = f"{level}_{cid}/"
                w = {k[len(prefix) :]: archive[k] for k in archive.files if k.startswith(prefix)}
                if not np.array_equal(w["adj"], e.ADJ) or "critic.2.weight" not in w:
                    raise ValueError("Missing V3.3 value head or incompatible map")
                models[cid][level] = w
    return models


def values(w, states, cid):
    h = numpy_embeddings(w, np.stack([e.graph(s, cid) for s in states]))
    global_ctx = h.mean(1)
    # No selected command at a leaf. Use mean friendly formation location as focus.
    focus = []
    for state, nodes, fallback in zip(states, h, global_ctx):
        ids = [e.INDEX[u.tile_id] for (c, _), u in state.units.items() if c == cid]
        focus.append(nodes[ids].mean(0) if ids else fallback)
    z = np.concatenate([global_ctx, focus], 1) @ w["critic.0.weight"].T + w["critic.0.bias"]
    v = (z / (1 + np.exp(-np.clip(z, -40, 40)))) @ w["critic.2.weight"].T + w["critic.2.bias"]
    return np.tanh(v.ravel())


def position(s, cid):
    """Continuous opening estimate. Never roll the live RNG during a search."""
    foe = e.OTHER[cid]
    forces = defaultdict(Counter)
    for (c, _), u in s.units.items():
        if not u.dived:
            forces[u.tile_id, c].update(u.strength)
    score = 0.0
    for tid in {k[0] for k in forces}:
        tile = s.tiles[tid]
        left, right = forces[tid, cid], forces[tid, foe]
        if tile.is_sea:
            strength = lambda f: sum(f[k] for k in ("SS", "CR", "BB", "CV"))
            diff = strength(left) - strength(right)
            if tile.convoys:
                score += 0.4 * np.sign(diff)
            continue
        a, b = _power(left), _power(right)
        if a and b:
            score += 0.28 * (_front_value(left, right) - _front_value(right, left))
        if not (a or b or left["bmr"] or right["bmr"]):
            continue
        for country, invader, defender, army, defense, sign in (
            (foe, left, right, a, b, 1),
            (cid, right, left, b, a, -1),
        ):
            if tid not in s.countries[country].tile_ids:
                continue
            builds = s.pending_deployments.get(country, {}).get(tid, {})
            if army:
                ratio = army / (army + defense + 1)
                score += (
                    sign
                    * ratio
                    * (0.8 + tile.victory_points * 0.5 + 9 * tile.is_capital + 0.4 * build_value(builds))
                )
            elif builds and invader["bmr"]:
                score += sign * 0.22 * _raid_value(builds, invader["bmr"])
    return score


def candidates(s, cid, w, rng, k, last_bid):
    """Sample order sequences autoregressively and cross each with the most likely bids."""
    decision = e.Decision(s, cid)
    out, seen = [], set()
    for trial in range(k):
        gen = e.planning_steps(decision, last_bid, patrol=True, avoid_empty_raids=True)
        trace, action, logp = [], None, 0.0
        bids, bid_feature = [(0, 1.0)], None
        while True:
            try:
                _, f = gen.send(action)
            except StopIteration as done:
                plan = done.value
                break
            p = prob(numpy_scores(w, f).astype(float))
            if f[2][0, 2]:
                bid_feature = f
                options = list(np.argsort(-p)[:4])
                if 0 not in options:
                    options[-1] = 0
                bids = [(int(i), float(p[i])) for i in options]
                action = int(np.argmax(p))
            else:
                action = int(rng.choice(len(p), p=p)) if trial else int(np.argmax(p))
                logp += np.log(max(p[action], 1e-12))
                trace.append((f, action))
        key = tuple((o["unit_id"], o["to_tile_id"]) for o in plan["orders"])
        if key in seen:
            continue
        seen.add(key)
        for bid, q in bids:
            path = trace + [(bid_feature, bid)] if bid_feature is not None else trace
            prior = logp / max(1, len(trace)) + np.log(max(q, 1e-12))
            out.append((dict(plan, oil_bid=bid), path, prior, key))
    return out


def rail_balance(before, leaf, cid):
    """Value formations actually stranded in a simulated pair of public-board plans."""
    balance = 0.0
    for move in leaf.movement_log:
        if move["status"] != "invalid":
            continue
        country, dst = move["country_id"], move["to_tile_id"]
        unit = before.units.get((country, move["unit_id"]))
        if (unit is None or unit.unit_type != e.UnitType.ARMY or dst not in before.countries[country].tile_ids
                or before.tiles[unit.tile_id].is_sea or before.tiles[dst].is_sea
                or dst in before.tiles[unit.tile_id].neighbor_ids):
            continue
        balance += (-1 if country == cid else 1) * sum(unit.strength.values())
    return 0.12 * balance


def plan(state, cid, models, rng, k=5, last_bid=-1):
    # Reconstruct both players from public information even if the second bot
    # runs after its opponent has committed or a client restored a save.
    s = replace(
        state,
        planning_bids={},
        planning_orders={},
        turn_order_picker_queue=(),
        turn_order=tuple(None for _ in state.countries),
    )
    foe = e.OTHER[cid]
    w = models[cid]["strategy"]
    own = candidates(s, cid, w, rng, k, last_bid)
    enemy = candidates(s, foe, models[foe]["strategy"], rng, k, -1)
    leaves = {}
    for (a, _, _, ka), (b, _, _, kb) in product(own, enemy):
        for first in (cid, foe):
            key = ka, kb, first
            if key in leaves:
                continue
            temp = replace(
                s,
                round_state=replace(s.round_state, phase=e.Phase.MOVEMENT),
                turn_order=(first, e.OTHER[first]),
                planning_orders={cid: a["orders"], foe: b["orders"]},
            )
            sim = e.GameEngine(temp)
            leaves[key] = sim.resolve_movement(
                s.round_state.officers.scheduler, expected_round=s.round_state.round_number
            )
    leaf_values = values(w, list(leaves.values()), cid)
    results = {
        key: position(leaf, cid) + rail_balance(s, leaf, cid) + 1.5 * value
        for (key, leaf), value in zip(leaves.items(), leaf_values)
    }
    matrix = np.zeros((len(own), len(enemy)))
    for i, (a, _, _, ka) in enumerate(own):
        for j, (b, _, _, kb) in enumerate(enemy):
            delta = a["oil_bid"] - b["oil_bid"]
            lead = 1 if delta > 0 else 0 if delta < 0 else 0.5
            matrix[i, j] = lead * results[ka, kb, cid] + (1 - lead) * results[ka, kb, foe] - 0.18 * delta
    priors = [prob(np.array([row[2] for row in entries])) for entries in (own, enemy)]
    mix, _ = matches(matrix, prior=priors)
    # Keep a small policy component against errors in the opponent model.
    mix = 0.85 * mix + 0.15 * priors[0]
    selected = int(rng.choice(len(own), p=mix / mix.sum()))
    return own[selected][0], own[selected][1], mix


def _branches(s, cid, index):
    orders = s.planning_orders[cid]
    order = orders[index]
    unit = s.units.get((cid, order["unit_id"]))
    dst = order["to_tile_id"]
    paths = [None]
    if unit and e.fighters_only(unit) and dst in e.empty_fighter_targets(s, cid):
        # The enemy may have left or a supporting move may have failed.
        # Only allow cancellation until the army or bomber actually arrives.
        paths = []
    elif unit and unit.unit_type == e.UnitType.NAVY:
        src = unit.tile_id
        if src == dst:
            paths = navy_round_trip_paths(cid, src, s.countries, s.tiles, s.scenario_id)
        else:
            paths += [
                [src, mid, dst]
                for mid in s.tiles[src].neighbor_ids
                if mid in s.tiles and s.tiles[mid].is_sea and dst in s.tiles[mid].neighbor_ids
            ]
    actor = s.round_state.officers.scheduler
    pending = [(path, {}) for path in paths]
    while pending:
        path, leave = pending.pop()
        engine = e.GameEngine(s)
        try:
            next_s = engine.execute_movement_order(actor, cid, index, path=path, leave_by_tile=leave)
        except PinChoiceRequired as pin:
            info = pin.info
            tid = info["tile_id"]
            if tid not in leave:
                options = set()
                for priority in (manager._LOW_TO_HIGH_TROOPS, manager._LOW_TO_HIGH_TROOPS[::-1]):
                    group = manager._take(info["strength"], info["must_leave"], priority)
                    key = tuple(sorted(group.items()))
                    if key not in options:
                        pending.append((path, {**leave, tid: group}))
                        options.add(key)
            continue
        except ValueError:
            continue
        if not next_s.neutral_choice and next_s.movement_order_states[cid][index] == "moved":
            yield next_s, (index, path, leave, False)
    yield e.GameEngine(s).skip_movement_order(actor, cid, index), (index, None, None, True)


def beam(state, cid, w, width=3):
    """Plan a sequence within one country only. Never inspect a later country's orders."""
    active = state.turn_order[state.movement_turn_index]
    if active != cid:
        raise ValueError("Outside movement turn")
    start = replace(
        state,
        planning_orders={cid: state.planning_orders[cid]},
        movement_order_states={cid: state.movement_order_states[cid]},
        turn_order=(cid,),
        movement_turn_index=0,
    )
    sequences = [(start, [], 0.0)]
    for _ in range(start.movement_order_states[cid].count("pending")):
        nodes = []
        for s, path, prior in sequences:
            choices = [i for i, status in enumerate(s.movement_order_states[cid]) if status == "pending"]
            for i in choices[:2]:
                for child, move in _branches(s, cid, i):
                    # Policy proposed the written move. Prefer execution and original order on ties.
                    nodes.append((child, path + [move], prior - 0.18 * move[-1] - 0.04 * (i != choices[0])))
        vs = values(w, [c[0] for c in nodes], cid)
        scores = [position(child, cid) + 0.8 * v + p for (child, _, p), v in zip(nodes, vs)]
        sequences = [nodes[i] for i in np.argsort(-np.array(scores))[:width]]
    return sequences[0][1]
