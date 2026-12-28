"""Local zero-sum combat model. Real turns always use the engine's D12s."""

from collections import Counter
from functools import lru_cache
from itertools import product
from math import comb

import numpy as np

from rl.east_v3.env import OTHER
from rl.east_v3.front import GROUND, VALUE, _overflow, _raid_value
from server.warroom_server.game import combat_session as rules


def matches(payoff, steps=48, prior=None):
    """Simultaneous regret matching, returning average play on the restricted game."""
    a = np.asarray(payoff, dtype=float)
    m, n = a.shape
    x, y = prior if prior is not None else (np.full(m, 1 / m), np.full(n, 1 / n))
    rx, ry = np.zeros(m), np.zeros(n)
    sx, sy = rx.copy(), ry.copy()
    for _ in range(steps):
        sx += x
        sy += y
        u, v = a @ y, x @ a
        value = x @ u
        rx = np.maximum(0, rx + u - value)
        ry = np.maximum(0, ry + value - v)
        if rx.sum():
            x = rx / rx.sum()
        if ry.sum():
            y = ry / ry.sum()
    return sx / steps, sy / steps


# A compact ground token is (type, stance, current HP, initial HP).
def _damage(token):
    k, _, hp, full = token
    return VALUE[k] * (1 if not hp else 0.4 * (full - hp) / full)


@lru_cache(maxsize=65536)
def _land_loss(tokens, hits):
    """Attacker maximizes damage in legal color order, including black/white combinations."""
    if not any(hits):
        return sum(map(_damage, tokens)) + (2 if not any(t[2] for t in tokens) else 0)
    i = next(i for i, count in enumerate(hits) if count)
    color = rules.COLORS[i]
    rest = hits[:i] + (hits[i] - 1,) + hits[i + 1 :]
    slots = set()
    outcomes = []
    for j, (k, stance, hp, full) in enumerate(tokens):
        if (k, stance) in slots or not rules._can_hit_token(
            color, {"troop": k, "stance": stance, "hp": hp}, "surface"
        ):
            continue
        slots.add((k, stance))
        changed = tokens[:j] + ((k, stance, hp - 1, full),) + tokens[j + 1 :]
        outcomes.append(_land_loss(changed, rest))
    return max(outcomes) if outcomes else _land_loss(tokens, rest)


@lru_cache(maxsize=128)
def _rolls(dice, types, immune):
    # Combine colors without an eligible target into one miss face.
    weights = [rules.DICE_FACES.count(c) if k in types else 0 for k, c in zip(GROUND, rules.COLORS)]
    weights += [0, int(not immune), int(not immune)]
    rows = []

    def visit(i, left, hits, multiplicity):
        if i == len(weights):
            miss = len(rules.DICE_FACES) - sum(weights)
            rows.append((hits, multiplicity * miss**left / len(rules.DICE_FACES) ** dice))
            return
        for n in range((left if weights[i] else 0) + 1):
            visit(i + 1, left - n, hits + (n,), multiplicity * comb(left, n) * weights[i] ** n)

    visit(0, dice, (), 1)
    return rows


@lru_cache(maxsize=8192)
def expected_loss(tokens, dice, immune):
    """Exact for a single surface batch of ground troops, before repairs."""
    kinds = tuple(sorted({t[0] for t in tokens}))
    return sum(p * _land_loss(tokens, hits) for hits, p in _rolls(dice, kinds, immune))


def _stances(force, sea, mission=None):
    slots = rules.OCEAN_SLOTS if sea else rules.LAND_SLOTS
    groups = []
    for k, count in sorted(force.items()):
        if count <= 0:
            continue
        opts = [s for s in slots if s["troop"] == k]
        if k == "bmr" and mission:
            opts = [s for s in opts if s["stance"] == mission]
        if len(opts) == 1:
            groups.append([(opts[0],) * count])
        elif len(opts) == 2:
            splits = range(count + 1) if sum(force.values()) <= 4 else (0, count)
            groups.append([(opts[0],) * i + (opts[1],) * (count - i) for i in splits])
    for blocks in product(*groups):
        tokens = [s for block in blocks for s in block]
        mode = {}
        for s in tokens:
            mode.setdefault(s["troop"], Counter())[s["stance"]] += 1
        air = min(30, sum(t["air"] for t in tokens))
        surface = min(30, sum(t["surface"] for t in tokens if t["surface_label"] != "轰炸"))
        ranks = tuple((t["troop"], t["stance"], t["hp"], t["hp"]) for t in tokens)
        yield mode, air, surface, ranks


def _estimate(side, other, sea, exact):
    """Expected damage suffered by side. Larger engagements use capped colored hit means."""
    _, _, _, tokens = side
    _, enemy_air, dice, opponents = other
    kinds = {t[0] for t in tokens} - {"ftr", "bmr"}
    opposing = {t[0] for t in opponents} - {"ftr", "bmr"}
    immune = len(kinds) > len(opposing)
    if exact:
        return expected_loss(tokens, dice, immune)
    hp = Counter()
    for k, stance, health, _ in tokens:
        hp[k] += health
    cost = 0.0
    for k, face in zip(("SS", "CR", "CV", "BB") if sea else GROUND, rules.COLORS):
        if hp[k]:
            hits = dice * rules.DICE_FACES.count(face) / 12 - _overflow(dice, face, hp[k])
            cost += VALUE[k] * hits / (3 if k in ("CV", "BB") else 2)
    if kinds and not immune:
        cost += min(sum(hp[k] for k in kinds), dice / 8)
    if sea and kinds.intersection({"CV", "BB"}):
        cost -= min(cost, sum(t[1] == "护航" for t in tokens) * dice / 16)
    for k, face in [("ftr", "green"), ("bmr", "red")]:
        if hp[k]:
            cost += VALUE[k] * min(hp[k], enemy_air * (rules.DICE_FACES.count(face) + 0.5) / 12) / 2
    return cost


def solve_stances(d):
    b = d.payload()["battle"]
    cid, foe, tid = d._cid, OTHER[d._cid], b["tile_id"]
    sea = b["is_sea"]
    forces = b["forces"]
    mine, theirs = forces[cid], forces.get(foe, {})

    def options(country, troops):
        mission = None
        if not sea and troops.get("bmr"):
            builds = d._state.pending_deployments.get(OTHER[country], {}).get(tid, {})
            if b["owner"] != country and builds and not any(troops.get(k) for k in GROUND):
                mission = "战略轰炸"
            elif b["owner"] == country or (
                builds
                and sum(troops.get(k, 0) for k in GROUND)
                >= sum(forces.get(OTHER[country], {}).get(k, 0) for k in GROUND)
            ):
                mission = "空地支援"
        return list(_stances(troops, sea, mission))

    own, enemy = options(cid, mine), options(foe, theirs)
    if len(own) == 1:
        return {"stances": own[0][0]}
    exact = not sea and set(mine) | set(theirs) <= set(GROUND) and max(t[2] for t in own + enemy) <= 8

    def raid(country, stance):
        count = stance[0].get("bmr", {}).get("战略轰炸", 0)
        builds = d._state.pending_deployments.get(OTHER[country], {}).get(tid, {})
        return _raid_value(builds, count)

    a = np.array(
        [
            [
                _estimate(y, x, sea, exact) - _estimate(x, y, sea, exact) + raid(cid, x) - raid(foe, y)
                for y in enemy
            ]
            for x in own
        ]
    )
    # Pure maximin is stable for replay and does not observe enemy choices.
    return {"stances": own[int(a.min(axis=1).argmax())][0]}


def best_hit(session, attacker):
    """Search the actual pending batch. Defender minimizes damage by accepting/declining escort."""
    defender = OTHER[attacker]
    side = rules._side_of(defender)

    def search(s, depth):
        tokens = rules._tokens_by_side(s)[side]
        hits = s["pending_hits"][side]
        color = next((k for k in rules.COLORS if hits.get(k)), None)
        if not color or depth == 0:
            return sum(_damage((t["troop"], t["stance"], t["hp"], t["max_hp"])) for t in tokens), None
        escort = s.get("pending_escort_target")
        if escort:
            take = rules.assign_combat_hit(s, defender, color, "CR", "护航", actor_country_id=defender)
            refuse = rules.decline_combat_escort(s, defender)
            return min((search(t, depth - 1)[0], name) for t, name in [(take, "escort"), (refuse, "decline")])
        moves = []
        seen = set()
        for tok in sorted(tokens, key=lambda t: t["hp"]):
            slot = tok["troop"], tok["stance"]
            if slot in seen or not rules._can_hit_token(color, tok, s["stage"]):
                continue
            seen.add(slot)
            next_s = rules.assign_combat_hit(
                s, defender, color, *slot, actor_country_id=attacker, unit_id=tok["unit_id"]
            )
            moves.append((search(next_s, depth - 1)[0], tok))
        return max(moves, key=lambda x: x[0]) if moves else (0.0, None)

    return search(session, 10 if len(session["tokens"]) <= 5 else 4)[1]
