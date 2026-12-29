"""Public, per-draft tactical estimates shared by Eastern Front play and PPO."""

from collections import Counter, defaultdict
from dataclasses import replace
from functools import lru_cache
from math import comb

from server.warroom_server.ai.manager import _LOW_TO_HIGH_TROOPS, _take
from server.warroom_server.game.combat_session import DICE_FACES, MAX_DICE_PER_STAGE, _BOMB_TROOPS
from server.warroom_server.game.models import UnitType
from server.warroom_server.game.movement import _required_pinned_troops, find_movement_route
from server.warroom_server.game.refit import MAX_UNIT_SIZE, valid_air_landing_tiles


VALUE = dict(inf=1, art=2, arm=3, ftr=3, bmr=4, BB=7, CV=7, CR=4, SS=3)
GROUND = ("inf", "art", "arm")
PRIOR_SCALE = 4.0


def build_value(builds):
    return sum(VALUE.get(k, 1) * n for k, n in builds.items())


def stack_composition_score(force) -> float:
    """Score a ground force for three-color completeness and 1+1+N concentration."""
    c_inf = int(force.get("inf", 0))
    c_art = int(force.get("art", 0))
    c_arm = int(force.get("arm", 0))
    counts = sorted((c_inf, c_art, c_arm))
    size = counts[0] + counts[1] + counts[2]
    if size <= 0:
        return 0.0
    kinds = (counts[0] > 0) + (counts[1] > 0) + (counts[2] > 0)
    if kinds == 1:
        return 0.0
    if kinds == 2:
        return 0.25
    # All three land arms present (三色齐全): strongly reward 1+1+N concentration.
    score = 0.85
    if counts[0] == 1 and counts[1] == 1:
        if counts[2] >= 3:
            score += 0.75 + 0.08 * min(4, counts[2] - 3)
            if c_arm == counts[2]:
                score += 0.18  # green (2/12) is the rarest colored die
            elif c_art == counts[2]:
                score += 0.06
        else:
            score += 0.25 * (counts[2] - 1)
    elif counts[0] == 1 and counts[1] == 2 and counts[2] >= 3:
        score += 0.30
    else:
        score += 0.15 * (counts[2] - counts[1]) / max(1, size - 2)
    return score


def _front_tiles(state, cid):
    enemy = {t for c, country in state.countries.items() if c != cid
             for t in country.tile_ids if not state.tiles[t].is_sea}
    enemy.update(u.tile_id for (c, _), u in state.units.items()
                 if c != cid and u.unit_type == UnitType.ARMY and not state.tiles[u.tile_id].is_sea)
    return enemy | {n for tid in enemy for n in state.tiles[tid].neighbor_ids}


def production_mix(allocations, state=None, cid=None) -> float:
    """Reward factory builds that establish three-color and 1+1+N land stacks."""
    best_batch = 0.0
    line = _front_tiles(state, cid) if state is not None and cid is not None else None
    for tid, troops in allocations.items():
        g = {k: int(troops.get(k, 0)) for k in GROUND}
        if min(g.values()) > 0:
            weight = 1.0 if line is None or tid in line else 0.5
            best_batch = max(best_batch, weight * 0.55 * stack_composition_score(g))

    if state is None or cid is None:
        return min(1.8, best_batch)

    existing_by_tile = defaultdict(Counter)
    for (owner, _), u in state.units.items():
        if owner == cid and u.unit_type == UnitType.ARMY and not state.tiles[u.tile_id].is_sea:
            existing_by_tile[u.tile_id].update(u.strength)
    for tid, pend in state.pending_deployments.get(cid, {}).items():
        if tid in state.tiles and not state.tiles[tid].is_sea:
            for k in GROUND:
                if pend.get(k, 0):
                    existing_by_tile[tid][k] += int(pend[k])

    best_gain = 0.0
    for tid, troops in allocations.items():
        add_g = Counter({k: int(troops.get(k, 0)) for k in GROUND if troops.get(k, 0)})
        if not add_g:
            continue
        before = existing_by_tile[tid]
        after = before + add_g
        gain = stack_composition_score(after) - stack_composition_score(before)
        if tid not in line:
            gain *= 0.5
        if gain > best_gain:
            best_gain = gain

    # Also mildly reward filling nation-wide missing ground arms across all factories.
    total_batch = Counter()
    for troops in allocations.values():
        for k in GROUND:
            if troops.get(k, 0):
                total_batch[k] += int(troops[k])
    macro = 0.20 * stack_composition_score(total_batch) if min(total_batch.get(k, 0) for k in GROUND) > 0 else 0.0
    return min(1.8, max(best_batch, 0.70 * best_gain) + macro)


def battle_tactics_bonus(rep: dict, cid: str, foe: str) -> float:
    """Dense battle-level shaping for force advantage, three colors, and 1+1+N stacks."""
    if not isinstance(rep, dict) or rep.get("stage") != "结算":
        return 0.0
    forces = rep.get("participating_units") or {}
    own_raw = forces.get(cid) or {}
    foe_raw = forces.get(foe) or {}
    own = [int(own_raw.get(k, 0)) for k in GROUND]
    opp = [int(foe_raw.get(k, 0)) for k in GROUND]
    if sum(own) <= 0 or sum(opp) <= 0:
        return 0.0
    own_kinds = sum(x > 0 for x in own)
    opp_kinds = sum(x > 0 for x in opp)
    bonus = 0.0
    if own_kinds > opp_kinds:
        bonus += 0.14
    elif own_kinds < opp_kinds:
        bonus -= 0.10
    if own_kinds == 3:
        bonus += 0.10
        s = sorted(own)
        if s[0] == 1 and s[1] == 1 and s[2] >= 3:
            bonus += 0.14
            if own[2] == s[2]:  # arm main
                bonus += 0.04
        elif s[0] == 1 and s[1] <= 2 and s[2] >= 3:
            bonus += 0.06
    return bonus


def board_combined_arms_bonus(state, cid: str) -> float:
    """Mild per-round state shaping encouraging three-color 1+1+N ground stacks."""
    by_tile = defaultdict(Counter)
    for (owner, _), u in state.units.items():
        if owner == cid and u.unit_type == UnitType.ARMY and not state.tiles[u.tile_id].is_sea:
            by_tile[u.tile_id].update(u.strength)
    line = _front_tiles(state, cid)
    scores = [
        stack_composition_score(force) * (1.0 if tid in line else 0.5)
        for tid, force in by_tile.items()
        if sum(force.get(k, 0) for k in GROUND) >= 3
    ]
    if not scores:
        return 0.0
    # Normalize mean stack_composition_score (~0..2.0) into [0, 1].
    return min(1.0, sum(scores) / (2.0 * len(scores)))


def _power(force):
    # Upper bound on attacking ground dice. Aircraft never give force advantage.
    return min(MAX_DICE_PER_STAGE, 2 * force["inf"] + 2 * force["art"] + 4 * force["arm"])


@lru_cache(maxsize=2048)
def _overflow(dice, face, hp):
    """Expected colored hits lost once the matching ranks are exhausted."""
    p = DICE_FACES.count(face) / len(DICE_FACES)
    return sum((n - hp) * comb(dice, n) * p**n * (1 - p)**(dice - n)
               for n in range(hp + 1, dice + 1))


def _front_value(force, enemy):
    """Compare land stacks before stances, using two HP per ground token as a baseline."""
    power = _power(force)
    if not power:
        return 0.0
    kinds = sum(force[k] > 0 for k in GROUND)
    opposing = sum(enemy[k] > 0 for k in GROUND)
    dice = _power(enemy)
    # Compare against an even three-color line. A 1+1+N force keeps all
    # colors while wasting more incoming hits than an evenly divided force.
    size = sum(force[k] for k in GROUND)
    concentration = 0.0
    if kinds == 3:
        for k, face in zip(GROUND, ("yellow", "blue", "green")):
            concentration += _overflow(dice, face, 2 * force[k]) - _overflow(dice, face, round(2 * size / 3))
    # A type lead cancels enemy black/white hits; a deficit grants them that protection.
    advantage = (dice if kinds > opposing else -power if kinds < opposing else 0) / 6
    comp = stack_composition_score(force)
    return 0.55 * kinds + 0.08 * power + 0.60 * advantage + 0.45 * concentration + 0.55 * comp


def prefer_capture(own, enemy):
    """Require ground presence; a bomber cannot secure a factory."""
    return _power(own) > 0 and _power(own) >= _power(enemy)


def _raid_value(builds, bombers):
    """Approximate reachable value with four dice per bomber, counting black only once."""
    if not bombers:
        return 0.0
    dice = 4 * bombers
    value = 0.0
    leftovers = []
    for face, troops in _BOMB_TROOPS.items():
        hits = dice * DICE_FACES.count(face) / len(DICE_FACES)
        for troop in sorted(troops, key=VALUE.get, reverse=True):
            count = builds.get(troop, 0)
            used = min(hits, count)
            hits -= used
            value += used * VALUE[troop]
            if count > used:
                leftovers.append((VALUE[troop], count - used))
    black = dice * DICE_FACES.count("black") / len(DICE_FACES)
    for worth, count in sorted(leftovers, reverse=True):
        used = min(black, count)
        value += used * worth
        black -= used
    return value


def _interception_tiles(state, foe, stations):
    """Public threats only. A land unit can enter an enemy station by one step, not by rail."""
    threats = set()
    for (owner, _), u in state.units.items():
        if owner != foe or u.unit_type != UnitType.ARMY:
            continue
        src = state.tiles[u.tile_id]
        for tid in stations.intersection(src.neighbor_ids) - threats:
            pinned = _required_pinned_troops(
                u, foe, src, state.units, pact_active=state.pact_active,
                next_tile=state.tiles[tid], countries=state.countries,
            )
            if pinned >= sum(u.strength.values()):
                continue
            path, _ = find_movement_route(
                foe, u, tid, state.countries, state.tiles, state.units, state.railways,
                pact_active=state.pact_active, scenario_id=state.scenario_id,
            )
            if path:
                threats.add(tid)
    return threats


class RailPlan:
    """Score only legal reserve moves. Never change a destination after bids are revealed."""

    def __init__(self, state, cid, foe, legal, paths, distance, last_bid, max_bid):
        their_oil = state.countries[foe].stockpile.oil
        self.expected = min(their_oil, last_bid if last_bid >= 0 else 2)
        # Don't rely on winning a bidding war at the cost of the last production oil.
        reserve = 2 if their_oil > state.countries[cid].stockpile.oil else 0
        self.can_lead = max_bid > self.expected and state.countries[cid].stockpile.oil > self.expected + reserve
        stations = {tid for path in paths.values() for tid in path[1:]}
        threats = _interception_tiles(state, foe, stations)
        self.risks = {key: threats.intersection(path[1:]) for key, path in paths.items()}
        self.load = Counter()
        self.exposed = 0
        self.stalled = set()
        self.staging = set()
        self.progress = {}
        self.can_advance = set()
        self.failed = {o["target"] for o in state.previous_operations.get(cid, ())
                       if o.get("result") in ("skipped", "invalid")}
        own = set(state.countries[cid].tile_ids)
        for uid, options in legal.items():
            u = state.units[cid, uid]
            depth = distance.get(u.tile_id, 0)
            if u.unit_type != UnitType.ARMY or depth <= 1 or u.tile_id not in own:
                continue
            origins = state.army_origins.get((cid, uid), ())
            if len(origins) == 2:
                a, b = (distance.get(t, 0) for t in origins)
                if 1 < a <= b <= depth:
                    self.stalled.add(uid)
            risky = {dst for dst, *_ in options if self.risks.get((uid, dst))}
            for dst, *_ in options:
                if dst not in own or dst not in distance:
                    continue
                self.progress[uid, dst] = depth - distance[dst]
                if depth > distance[dst]:
                    self.can_advance.add(uid)
                if (depth > distance[dst] and not self.risks.get((uid, dst))
                        and risky.intersection(state.tiles[dst].neighbor_ids)):
                    self.staging.add((uid, dst))

    def commit(self, uid, dst, movable):
        risks = self.risks.get((uid, dst))
        if risks:
            # One formation can cross several threatened stations. Count its troops just once.
            self.exposed += movable
            self.load.update({tid: movable for tid in risks})

    def adjustment(self, uid, dst):
        key = uid, dst
        risk = self.risks.get(key)
        stalled = uid in self.stalled
        progress = self.progress.get(key)
        score = 0.0
        if progress is not None and uid in self.can_advance:
            if progress > 0:
                score += 1.5 if stalled else 0.45
            else:
                score -= 2.5 if stalled else 1.25
        if risk:
            shared = max(self.load[t] for t in risk)
            score -= 0.20 + min(0.9, 0.10 * shared)
            if not self.can_lead or stalled or dst in self.failed:
                score -= 2.4
        elif key in self.staging:
            score += 2.8 if stalled or not self.can_lead else 0.25
        return score

    def bid_score(self, bid):
        # A tie protects half the expected force. Additional oil beyond a winning bid
        # buys no extra protection. Retain the network's production opportunity cost.
        if not self.exposed:
            return 0.0
        concentration = max(self.load.values())
        value = min(PRIOR_SCALE, 0.10 * self.exposed + 0.45 * max(0, concentration - 6))
        lead = 1.0 if bid > self.expected else 0.5 if bid == self.expected else 0.0
        return value * (lead - 0.5) - 0.12 * max(0, bid - self.expected)


class FrontPlan:
    def __init__(self, state, cid, foe, *, patch1_policy=False):
        self.state, self.cid = state, cid
        self.own, self.enemy = defaultdict(Counter), defaultdict(Counter)
        for (owner, _), unit in state.units.items():
            if owner in (cid, foe) and not state.tiles[unit.tile_id].is_sea:
                (self.own if owner == cid else self.enemy)[unit.tile_id].update(unit.strength)
        self.own_tiles = set(state.countries[cid].tile_ids)
        self.foe_capitals = {tid for tid in state.countries[foe].tile_ids if state.tiles[tid].is_capital}
        self.builds = {tid: troops for tid, troops in state.pending_deployments.get(foe, {}).items()
                       if tid in state.countries[foe].tile_ids and build_value(troops)}
        self.front = {}
        for tid in state.countries[cid].tile_ids:
            threat = max((self.enemy[n] for n in state.tiles[tid].neighbor_ids), key=_power, default=None)
            if threat and _power(threat):
                self.front[tid] = threat
        self.can_land = {}
        self.approach_needs = {}
        if cid == "SOV" and "R1" in self.own_tiles and not patch1_policy:
            # Only free ground strength one step from each approach can reinforce
            # an attack there. Count defenders pinning it at the start of planning.
            for tid in state.tiles["R1"].neighbor_ids:
                if tid not in self.own_tiles or state.tiles[tid].is_sea:
                    continue
                incoming = sum(
                    max(0, sum(self.enemy[n][k] - self.own[n][k] for k in GROUND))
                    for n in state.tiles[tid].neighbor_ids if n != "R1"
                )
                if incoming:
                    self.approach_needs[tid] = min(MAX_UNIT_SIZE, incoming)

    def _cover(self, tid, moving, *, leaving=False):
        """How many of these troops would fill (or open) a gap in the current draft?"""
        if tid not in self.approach_needs:
            return 0
        present = sum(self.own[tid][k] for k in GROUND)
        if leaving:
            present -= moving
        return min(moving, max(0, self.approach_needs[tid] - present))

    def _moving(self, uid, movable):
        unit = self.state.units[self.cid, uid]
        troops = Counter(unit.strength)
        pinned = sum(troops.values()) - movable
        if pinned > 0:
            troops.subtract(_take(unit.strength, pinned, _LOW_TO_HIGH_TROOPS))
        return troops

    def commit(self, uid, dst, movable):
        troops = self._moving(uid, movable)
        src = self.state.units[self.cid, uid].tile_id
        if not self.state.tiles[src].is_sea:
            self.own[src].subtract(troops)
        if not self.state.tiles[dst].is_sea:
            self.own[dst].update(troops)

    def score(self, uid, dst, movable):
        """Return a soft, bounded order preference, never changing the legal action mask."""
        score = self._tactical_score(uid, dst, movable)
        unit = self.state.units[self.cid, uid]
        if self.approach_needs and unit.unit_type == UnitType.ARMY:
            gain = self._cover(dst, movable) - self._cover(unit.tile_id, movable, leaving=True)
            score += 0.45 * gain
            return max(-PRIOR_SCALE, min(PRIOR_SCALE, score))
        return score

    def _tactical_score(self, uid, dst, movable):
        unit = self.state.units[self.cid, uid]
        src = unit.tile_id
        here, there = self.own[src], self.own[dst]
        enemy, builds = self.enemy[dst], self.builds.get(dst)
        if unit.unit_type == UnitType.AIR_FORCE:
            # Ground support matters most on close fronts with dice still available.
            support = 0.0
            fire = _power(there) + 3 * there["ftr"] + 4 * there["bmr"]
            if _power(there) and _power(enemy) and fire < MAX_DICE_PER_STAGE:
                support = min(1.6, _power(enemy) / fire) * min(1.0, (MAX_DICE_PER_STAGE - fire) / 4)
            if not builds or not unit.strength.get("bmr"):
                return max(-PRIOR_SCALE, min(PRIOR_SCALE, support))
            if dst not in self.can_land:
                s = self.state
                self.can_land[dst] = bool(valid_air_landing_tiles(
                    replace(unit, tile_id=dst), self.cid, s.countries, s.tiles, s.units, pact_active=s.pact_active))
            if not self.can_land[dst]:
                return -PRIOR_SCALE
            if prefer_capture(there, enemy):
                # Almost ours. Avoid destroying the prize on a free occupation.
                return support if _power(enemy) else -2.5
            already = there["bmr"]
            gain = _raid_value(builds, already + unit.strength["bmr"]) - _raid_value(builds, already)
            aa = 3 * enemy["ftr"] + 2 * enemy["art"] + enemy["arm"] + enemy["bmr"]
            escort = 3 * (there["ftr"] + unit.strength.get("ftr", 0))
            raw = min(3.8, 0.9 * gain) - 0.45 * max(0, aa - escort)
            return max(-PRIOR_SCALE, min(PRIOR_SCALE, raw))
        if unit.unit_type != UnitType.ARMY:
            return 0.0

        moving = self._moving(uid, movable)
        score = 0.0
        threat = self.enemy[src] if _power(self.enemy[src]) else self.front.get(src)
        if threat and _power(here):
            left = here - moving
            score -= 0.55 * max(0.0, _front_value(here, threat) - _front_value(left, threat))
        if self.state.tiles[dst].is_sea:
            return max(-PRIOR_SCALE, min(PRIOR_SCALE, score))
        combined = there + moving
        opposing = _power(enemy)
        if opposing:
            gain = _front_value(combined, enemy) - _front_value(there, enemy)
            score += gain if _power(there) else 0.65 * gain
            if _power(there) >= MAX_DICE_PER_STAGE:
                score -= 1.6
        elif dst in self.front:
            front_threat = self.front[dst]
            score += 0.65 * (_front_value(combined, front_threat) - _front_value(there, front_threat))
        elif dst in self.own_tiles and _power(there) and sum(combined[k] for k in GROUND) <= MAX_UNIT_SIZE:
            # Rear consolidation is only a tie-breaker. Combat composition keeps its full value.
            comp_gain = stack_composition_score(combined) - stack_composition_score(there)
            if comp_gain > 0:
                score += 0.07 * comp_gain
        if dst in self.foe_capitals:
            # Decisive capital strike stays high-priority without blindly drowning out front tactics.
            score += 2.8 if _power(there) < max(2, 1.5 * opposing) else 0.0
        elif builds:
            # Only the marginal improvement in occupation odds earns a bounded bonus.
            def odds(force):
                return min(1.0, _power(force) / max(2, 1.5 * opposing))
            score += min(3.2, 0.8 + 0.55 * build_value(builds)) * (odds(combined) - odds(there))
        return max(-PRIOR_SCALE, min(PRIOR_SCALE, score))
