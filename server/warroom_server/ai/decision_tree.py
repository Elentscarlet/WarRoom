"""Fast, zero-LLM tactical decision-tree opponent for War Room RL training & arena evaluation.

Integrates directly with `GameEngine`, `Decision`, and `ai.manager.advance`:
- Millisecond-level decisions across `PLANNING`, `COMBAT`, and `PRODUCTION`
- 100% rule-compliant (atomic sandbox verification guarantees zero illegal orders)
- Supports parameterized `StrategyProfile` presets and seeded jitter for RL opponent pools
"""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass, field, replace
import random
from typing import Mapping

from ..game.combat_session import LAND_SLOTS, MAX_DICE_PER_STAGE, _side_of
from ..game.engine import GameEngine
from ..game.models import CountryStatus, UnitType, available_command_tokens
from ..game.movement import are_enemies, find_movement_route
from ..game.phases import Phase
from ..game.production import RELIEF_TOTAL_COST
from ..game.refit import MAX_UNIT_SIZE
from .decision import Decision, _ai_strength_summary
from .manager import _step as _manager_step


# Relative combat power weights tuned to War Room's d12 faces & HP durability.
_SURFACE_POWER: dict[str, float] = {
    "arm": 3.4,
    "inf": 1.35,
    "art": 1.75,
    "ftr": 2.4,
    "bmr": 3.0,
    "BB": 4.2,
    "CV": 3.0,
    "CR": 2.4,
    "SS": 1.8,
}
_AIR_DICE_POTENTIAL: dict[str, float] = {
    "ftr": 3.0,
    "art": 2.0,
    "arm": 1.0,
    "bmr": 1.0,
    "BB": 2.0,
    "CV": 2.0,
    "CR": 2.0,
}


@dataclass(frozen=True)
class StrategyProfile:
    """Tunable tactical parameters to create diverse RL opponent pools."""

    name: str = "balanced"
    # Caution multiplier on the minimum force ratio for a pinning attack.
    attack_ratio: float = 1.15
    # Initiative budget on an eight-oil scale. Capital emergencies can exceed it.
    bid_aggression: float = 0.50
    # Desired fighter ratio relative to enemy air (1.0 = match, 1.3 = contest supremacy).
    air_parity_ratio: float = 1.15
    # Prefer bombing enemy factories/rails when bomber is safe.
    bombing_bias: float = 0.65
    # Max artillery fraction of total army (guards against the 3/12 blue-face trap).
    art_cap_ratio: float = 0.14
    # Willingness to split stacks to snipe empty tiles / double-tap frontlines.
    split_aggressiveness: float = 0.65
    # Optional exploration noise (0.0 = deterministic).
    epsilon: float = 0.0


PROFILES: dict[str, StrategyProfile] = {
    "balanced": StrategyProfile(name="balanced"),
    "blitz": StrategyProfile(
        name="blitz",
        attack_ratio=1.00,
        bid_aggression=0.65,
        air_parity_ratio=1.00,
        bombing_bias=0.35,
        art_cap_ratio=0.10,
        split_aggressiveness=0.85,
    ),
    "fortress": StrategyProfile(
        name="fortress",
        attack_ratio=1.35,
        bid_aggression=0.35,
        air_parity_ratio=1.25,
        bombing_bias=0.55,
        art_cap_ratio=0.18,
        split_aggressiveness=0.45,
    ),
    "air_raider": StrategyProfile(
        name="air_raider",
        attack_ratio=1.18,
        bid_aggression=0.45,
        air_parity_ratio=1.40,
        bombing_bias=0.90,
        art_cap_ratio=0.15,
        split_aggressiveness=0.60,
    ),
    "economy_macro": StrategyProfile(
        name="economy_macro",
        attack_ratio=1.25,
        bid_aggression=0.25,
        air_parity_ratio=1.05,
        bombing_bias=0.50,
        art_cap_ratio=0.10,
        split_aggressiveness=0.55,
    ),
}


def _bfs_distances(tiles: Mapping, starts: list[str], *, land_only: bool = True) -> dict[str, int]:
    dist: dict[str, int] = {}
    q: deque[str] = deque()
    for s in starts:
        if s in tiles and (not land_only or not tiles[s].is_sea):
            dist[s] = 0
            q.append(s)
    while q:
        cur = q.popleft()
        d = dist[cur]
        for nb in tiles[cur].neighbor_ids:
            if nb in dist or nb not in tiles:
                continue
            if land_only and tiles[nb].is_sea:
                continue
            dist[nb] = d + 1
            q.append(nb)
    return dist


def _tile_owner(state, tid: str) -> str | None:
    for cid, country in state.countries.items():
        if tid in country.tile_ids:
            return cid
    return None


def _stack_surface_power(strength: Mapping[str, int]) -> float:
    return sum(_SURFACE_POWER.get(t, 1.0) * n for t, n in strength.items() if n > 0)


def _tile_value(state, tid: str, my_cid: str) -> float:
    tile = state.tiles[tid]
    val = (
        tile.victory_points * 3.0
        + tile.base_production.oil * 5.5
        + tile.base_production.iron * 3.2
        + tile.base_production.osr * 1.4
        + (2.5 if tile.can_produce_units else 0.0)
    )
    if tile.is_capital:
        owner = _tile_owner(state, tid)
        val += 28.0 if owner == my_cid else 32.0
    if tile.can_produce_units:
        # Extra value for factories that currently have under-construction high-value units.
        for owner, by_tile in state.pending_deployments.items():
            pending = by_tile.get(tid) or {}
            if pending:
                val += 1.5 * sum(pending.values()) + 2.0 * (pending.get("arm", 0) + pending.get("ftr", 0))
    return val


_LAND = ("inf", "art", "arm")


def _field_power(force: Counter) -> float:
    """Compare whole battlefields. Extra types protect hits, but confer no movement bonus."""
    kinds = sum(force[t] > 0 for t in _LAND)
    power = _stack_surface_power(force)
    if kinds == 3:
        # A long rank with two singleton supporting colors wastes more incoming hits.
        power += 0.6 * sum(force[t] == 1 for t in _LAND)
    return power + 1.4 * max(0, kinds - 1)


def _coordinate_ground_fire(stances, counts, enemy_air):
    """Reach 30 surface dice with the fewest exposed ground troops when achievable."""
    inf, arm = counts.get("inf", 0), counts.get("arm", 0)
    fixed = sum(slot["surface"] * stances.get(slot["troop"], {}).get(slot["stance"], 0)
                for slot in LAND_SLOTS if slot["troop"] not in ("inf", "arm")
                and slot["surface_label"] == "对地")
    # Do not expose the whole infantry line just to chase a nominal cap.
    if fixed + inf + 4 * arm + min(1, inf) < MAX_DICE_PER_STAGE:
        return
    need = max(0, MAX_DICE_PER_STAGE - fixed - inf - 2 * arm)
    # Each attacking tank adds two dice per HP given up. Defending tanks
    # supply flak, so use an infantryman for the odd die against aircraft.
    tanks = min(arm, (need + (0 if enemy_air else 1)) // 2)
    foot = min(inf, max(0, need - 2 * tanks))
    if foot + 2 * tanks < need:
        tanks += 1
    for troop, attack, total in (("inf", foot, inf), ("arm", tanks, arm)):
        if total:
            stances[troop] = {k: v for k, v in (("进攻", attack), ("防御", total - attack)) if v}


class _FrontPlan:
    """One simultaneous plan. Only visible troops, control and previously revealed bids matter."""

    def __init__(self, state, cid, profile, limit, trace, rng):
        self.state = state
        self.cid = cid
        self.profile = profile
        self.limit = limit
        self.trace = trace
        self.orders = []
        self.assigned = set()
        self.routes = {}
        self.land = sorted(t for t, tile in state.tiles.items() if not tile.is_sea and not tile.is_impassable)
        self.own = set(state.countries[cid].tile_ids)
        self.foe = "SOV" if cid == "GER" else "GER"
        self.hostile = set(state.countries[self.foe].tile_ids)
        self.home, self.goal = ("G1", "R1") if cid == "GER" else ("R1", "G1")
        self.to_goal = _bfs_distances(state.tiles, [self.goal])
        self.to_front = _bfs_distances(state.tiles, sorted(self.hostile))
        self.armies, self.planes = {}, {}
        self.friendly = {t: Counter() for t in self.land}
        self.enemy = {t: Counter() for t in self.land}
        self.enemy_air = {t: Counter() for t in self.land}
        self.noise = {t: rng.uniform(-5, 5) * profile.epsilon for t in self.land} if profile.epsilon else {}
        for (owner, uid), u in sorted(state.units.items()):
            tid = u.tile_id
            if not sum(u.strength.values()):
                continue
            if u.unit_type == UnitType.ARMY and tid in self.friendly:
                if owner == cid:
                    self.friendly[tid].update(u.strength)
                    self.armies[uid] = u
                else:
                    self.enemy[tid].update(u.strength)
            elif u.unit_type == UnitType.AIR_FORCE:
                if owner == cid:
                    self.planes[uid] = u
                elif tid in self.enemy_air:
                    self.enemy_air[tid].update(u.strength)

        self.free = Counter()
        mobile = Counter()
        for t in self.land:
            balance = sum(self.friendly[t].values()) - sum(self.enemy[t].values())
            self.free[t] = max(0, balance)
            mobile[t] = max(0, -balance)
        self.pressure = {
            t: sum(self.enemy[t].values()) + sum(mobile[n] for n in state.tiles[t].neighbor_ids)
            for t in self.land
        }
        self.oil_edge = (state.countries[cid].can_gain_oil
                         and state.countries[cid].stockpile.oil > state.countries[self.foe].stockpile.oil)
        self.attacks = []
        self.rail_risk = 0
        self.splits = []
        self.tokens = available_command_tokens(cid, UnitType.ARMY, state.units)
        self.air = {t: Counter() for t in self.land}
        self.raids = set()

    def _route(self, uid, u, dest):
        key = uid, dest
        if key not in self.routes:
            s = self.state
            path, _ = find_movement_route(
                self.cid, u, dest, s.countries, s.tiles, s.units, s.railways,
                pact_active=s.pact_active, scenario_id=s.scenario_id,
            )
            self.routes[key] = path
        return self.routes[key]

    def _available(self, uid, u, dest):
        src = u.tile_id
        if uid in self.assigned or not self.free[src] or dest == src:
            return False
        # The capital cannot rely on planned arrivals. A lost bid may sever every railway.
        if src == self.home and self.pressure[src]:
            return False
        if not self.tokens and self.free[src] < sum(u.strength.values()):
            return False
        return bool(self._route(uid, u, dest))

    @staticmethod
    def _moving(unit, capacity):
        # Same leave-behind priority as manager._move, including earlier orders from this tile.
        remaining = Counter(unit.strength)
        leave = max(0, sum(remaining.values()) - capacity)
        for troop in _LAND:
            take = min(leave, remaining[troop])
            remaining[troop] -= take
            leave -= take
        return +remaining

    def _send(self, uid, unit, dest, reason):
        src = unit.tile_id
        self.assigned.add(uid)
        self.orders.append({"unit_id": uid, "to_tile_id": dest})
        if unit.unit_type == UnitType.ARMY:
            moving = self._moving(unit, self.free[src])
            if sum(moving.values()) < sum(unit.strength.values()):
                self.tokens -= 1  # partial move leaves a new pinned command
            elif (reason == "strike" and self.tokens >= 2 and self.profile.split_aggressiveness >= 0.5
                  and not self.pressure[dest] and not self.enemy_air[dest] and self.to_goal.get(dest, 9) > 1
                  and self.pressure[src] and sum(self.friendly[src].values()) == sum(moving.values())
                  and moving["inf"] >= 2 and sum(moving.values()) >= 5):
                # A pair survives the empty-province garrison roll. Retain the main
                # force on the threatened line without using another order.
                moving = Counter(inf=2)
                alias = f"s{len(self.splits) + 1}"
                self.splits.append({"op": "split", "unit_id": uid, "strength": dict(moving), "as": alias})
                self.orders[-1]["unit_id"] = alias
                self.tokens -= 1
            self.free[src] -= sum(moving.values())
            self.friendly[src] -= moving
            self.friendly[dest].update(moving)
            path = self._route(uid, unit, dest)
            if len(path) > 2 and any(self.pressure[t] for t in path):
                self.rail_risk += sum(moving.values())
        self.trace.append(f"ORD:{reason}:{src}->{dest}")

    def _rescue(self):
        target = self.pressure[self.home]
        if not target:
            return
        candidates = []
        for uid, u in self.armies.items():
            if self._available(uid, u, self.home):
                strength = self._moving(u, self.free[u.tile_id])
                path = self._route(uid, u, self.home)
                # Adjacent defenders can still enter a contested capital after losing initiative.
                candidates.append((len(path) == 2, _stack_surface_power(strength), uid))
        for _, _, uid in sorted(candidates, reverse=True):
            if len(self.orders) >= self.limit or sum(self.friendly[self.home].values()) >= target + 2:
                break
            u = self.armies[uid]
            if self._available(uid, u, self.home):
                self._send(uid, u, self.home, "rescue")

    def _strike(self, dest):
        """Assemble a legal group before scoring it, with no double counting of pinned troops."""
        defenders = self.enemy[dest]
        defense = _field_power(defenders)
        near_goal = self.to_goal.get(dest, 9)
        capital = dest == self.goal
        candidates = []
        for uid, u in self.armies.items():
            if dest not in self.state.tiles[u.tile_id].neighbor_ids or not self._available(uid, u, dest):
                continue
            power = _stack_surface_power(self._moving(u, self.free[u.tile_id]))
            # Avoid pulling a spearhead back from the enemy capital for a peripheral raid.
            if not capital and self.to_goal.get(u.tile_id, 9) < near_goal and not self.pressure[self.home]:
                continue
            candidates.append((power, uid))
        if not candidates:
            return None

        force = self.friendly[dest].copy()
        capacity = self.free.copy()
        tokens = self.tokens
        picked = []
        for _, uid in sorted(candidates, reverse=bool(defense or near_goal <= 1)):
            u = self.armies[uid]
            moving = self._moving(u, capacity[u.tile_id])
            if not moving:
                continue
            if sum(moving.values()) < sum(u.strength.values()):
                if not tokens:
                    continue
                tokens -= 1
            force.update(moving)
            capacity[u.tile_id] -= sum(moving.values())
            picked.append(uid)
            if len(picked) >= self.limit - len(self.orders):
                break
            if not capital and (not defense or _field_power(force) >= defense * 1.55):
                break

        power = _field_power(force)
        # Air can turn a close fight but cannot capture a province by itself.
        slots = self.limit - len(self.orders) - len(picked)
        support = sum(sorted((_stack_surface_power(u.strength) for uid, u in self.planes.items()
                              if self._route(uid, u, dest)), reverse=True)[:slots])
        if self._flak(dest) >= 5 and not self._decisive(dest, sum(force.values())):
            support = 0
        ratio = (power + min(power * 0.4, support * 0.5)) / max(1, defense)
        minimum = 0.65 if capital else self.profile.attack_ratio * 0.72
        if defense and ratio < minimum:
            return None
        score = _tile_value(self.state, dest, self.cid) + self.noise.get(dest, 0)
        score += (12 if self.oil_edge else 8) * max(0, 3 - near_goal)
        if not self.oil_edge and near_goal == 1 and sum(force.values()) <= sum(defenders.values()) + 1:
            score -= 15  # An isolated spearhead on the capital approach is easily surrounded.
        if capital:
            score += 200
        elif defense:
            score += 2 * min(sum(force.values()), sum(defenders.values()))
            score += min(12, 6 * (ratio - 1)) if self.oil_edge else min(20, 12 * (ratio - 1))
        else:
            score += 15
        return score, dest, picked

    def _attack(self):
        remaining = {t for t in self.land if t in self.hostile}
        while remaining and len(self.orders) < self.limit:
            best = max((x for t in sorted(remaining) if (x := self._strike(t))), default=None)
            if best is None:
                break
            _, dest, group = best
            for uid in group:
                self._send(uid, self.armies[uid], dest, "strike")
            self.attacks.append(dest)
            remaining.remove(dest)

    def _decisive(self, t, attackers):
        defenders = sum(self.enemy[t].values())
        return (t in (self.home, self.goal) or defenders >= 6
                or (self.to_goal.get(t) == 1 and attackers >= 3)
                or (self.state.tiles[t].in_conflict and min(attackers, defenders) >= 3))

    def _flak(self, t):
        return (3 * self.enemy_air[t]["ftr"] + self.enemy_air[t]["bmr"]
                + 2 * self.enemy[t]["art"] + self.enemy[t]["arm"])

    def _air_score(self, t, wing):
        """Estimate marginal support, including the cost of contesting the air first."""
        own, enemy = self.friendly[t], self.enemy[t]
        defenders = sum(enemy.values())
        attackers = sum(own.values())
        fighters = self.enemy_air[t]["ftr"]
        aa = self._flak(t)
        on_station = self.air[t]
        escort = max(0, fighters + self.enemy_air[t]["bmr"] - on_station["ftr"])
        if t in self.raids and escort and wing.get("ftr"):
            return 45, "escort"

        defending = t == self.home and self.pressure[t] > 0
        if defending or (attackers and self.pressure[t]):
            decisive = self._decisive(t, attackers)
            if not decisive and aa >= 5:
                return None
            # Reserve fighters to cover enemy air. Extra support lets armor and
            # infantry defend without dropping below the surface dice limit.
            def dice(planes):
                cap = min(planes["ftr"], fighters + self.enemy_air[t]["bmr"])
                return (own["inf"] + 2 * (own["art"] + own["arm"])
                        + 3 * (planes["ftr"] - cap) + 4 * planes["bmr"])

            before = min(MAX_DICE_PER_STAGE, dice(on_station))
            after = min(MAX_DICE_PER_STAGE, dice(on_station + Counter(wing)))
            cover = min(escort, wing.get("ftr", 0))
            if after <= before and not cover:
                return None
            score = 2 * min(attackers, defenders) + (after - before) + 3 * cover
            if decisive:
                score += 100 if t in (self.home, self.goal) else 36
            elif defenders:
                score += 26 - 3 * aa
            else:
                score += min(8, self.pressure[t])
            return score - 3 * sum(on_station.values()), "air_cas"

        if t not in self.hostile or attackers or not wing.get("bmr") or aa >= 5:
            return None
        tile = self.state.tiles[t]
        resources = tile.base_production
        pending = self.state.pending_deployments.get(self.foe, {}).get(t, {})
        value = (10 * sum(pending.values()) + 4 * resources.oil + 3 * resources.iron
                 + resources.osr + (3 if tile.can_produce_units and not tile.bomb_tokens else 0))
        if value and not on_station["bmr"]:
            return 14 + min(29, value * self.profile.bombing_bias) - 3 * aa, "air_bomb"
        return None

    def _air_support(self, limit):
        while len(self.orders) < limit:
            choices = []
            for uid, u in self.planes.items():
                if uid in self.assigned:
                    continue
                for t in self.land:
                    if not self._route(uid, u, t):
                        continue
                    mission = self._air_score(t, u.strength)
                    if mission:
                        score, role = mission
                        choices.append((score, uid, t, role))
            if not choices:
                break
            _, uid, dest, role = max(choices, key=lambda x: x[0])
            u = self.planes[uid]
            self.air[dest].update(u.strength)
            if role == "air_bomb":
                self.raids.add(dest)
            if dest == u.tile_id:
                self.assigned.add(uid)
            else:
                self._send(uid, u, dest, role)

    def _rebase(self):
        # A safe forward airfield can cover next round's front without flying
        # through AA this turn. Never stage on a threatened or contested tile.
        fronts = [t for t in self.land if t in self.hostile and self.to_goal.get(t, 9) <= 2
                  and any(self.friendly.get(n) for n in self.state.tiles[t].neighbor_ids)]
        if not fronts:
            return
        coverage = {}
        for t in self.land:
            if t not in self.own or self.pressure[t]:
                continue
            distance = _bfs_distances(self.state.tiles, [t], land_only=False)
            coverage[t] = sum(1 for f in fronts if distance.get(f, 9) <= 2)
        for uid, u in self.planes.items():
            if uid in self.assigned or len(self.orders) >= self.limit or coverage.get(u.tile_id):
                continue
            choices = [(count, t) for t, count in coverage.items()
                       if count > coverage.get(u.tile_id, 0) and self._route(uid, u, t)]
            if choices:
                self._send(uid, u, max(choices)[1], "rebase")

    def _mobilize(self):
        fronts = [t for t in self.land if t in self.own and (self.to_front.get(t) == 1 or self.enemy[t])]
        rear = [(uid, u) for uid, u in self.armies.items()
                if uid not in self.assigned and self.free[u.tile_id] and self.to_front.get(u.tile_id, 99) > 1]
        for uid, u in sorted(rear, key=lambda item: -_stack_surface_power(item[1].strength)):
            if len(self.orders) >= self.limit:
                return
            src = u.tile_id
            choices = []
            for t in fronts:
                if not self._available(uid, u, t):
                    continue
                path = self._route(uid, u, t)
                guard = sum(self.friendly[t].values())
                score = _tile_value(self.state, t, self.cid) * 0.45 - 7 * self.to_goal.get(t, 9)
                score += min(12, self.pressure[t] * 1.5) - 1.4 * guard
                if len(path) > 2 and any(self.pressure[p] for p in path):
                    score -= 4
                if t in self.state.tiles[self.home].neighbor_ids and self.pressure[t] > guard:
                    score += 8
                choices.append((score, t))
            if not choices:
                choices = [(-self.to_front[t], t) for t in self.state.tiles[src].neighbor_ids
                           if t in self.own and self.to_front.get(t, 99) < self.to_front.get(src, 99)
                           and self._available(uid, u, t)]
            if choices:
                self._send(uid, u, max(choices)[1], "reinforce")

    def orders_for_turn(self):
        self._rescue()
        self._attack()
        # Cover the decisive fight before spending every order on reserve marches.
        breakthrough = self.pressure[self.home] or self.goal in self.attacks or any(
            self.friendly[t] and self.enemy[t] and
            (sum(self.enemy[t].values()) >= 8 or self.state.tiles[t].in_conflict)
            for t in self.land
        )
        self._air_support(self.limit if breakthrough else min(self.limit, len(self.orders) + 2))
        self._mobilize()
        self._air_support(self.limit)
        self._rebase()
        return self.orders


@dataclass
class DecisionTreeOpponent:
    """Rule-based multi-phase decision tree opponent for RL training and evaluation."""

    profile: StrategyProfile = field(default_factory=lambda: PROFILES["balanced"])
    seed: int | None = None
    last_trace: list[str] = field(default_factory=list, init=False)

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)

    @classmethod
    def from_preset(cls, preset: str = "balanced", *, seed: int | None = None, epsilon: float | None = None) -> "DecisionTreeOpponent":
        base = PROFILES.get(preset)
        if base is None:
            raise ValueError(f"Unknown preset {preset!r}; choose from {sorted(PROFILES)}")
        if epsilon is not None:
            base = StrategyProfile(
                name=base.name,
                attack_ratio=base.attack_ratio,
                bid_aggression=base.bid_aggression,
                air_parity_ratio=base.air_parity_ratio,
                bombing_bias=base.bombing_bias,
                art_cap_ratio=base.art_cap_ratio,
                split_aggressiveness=base.split_aggressiveness,
                epsilon=epsilon,
            )
        return cls(profile=base, seed=seed)

    def decide(self, decision: Decision) -> dict:
        """Produce a validated JSON decision dict for PLANNING, COMBAT, or PRODUCTION."""
        self.last_trace = []
        if decision._battle:
            return self._decide_combat(decision._battle, decision._cid, decision._state)
        if not decision._planning:
            return self._decide_production(decision._state, decision._context, decision._unit_costs, decision._cid)
        return self._decide_planning(decision)

    def act(self, engine: GameEngine, cid: str) -> None:
        """Advance all pending actions for `cid` until human/other-agent input is required."""
        for _ in range(512):
            before = engine.state
            if before.game_winner:
                return
            phase = before.round_state.phase
            if phase == Phase.PLANNING:
                queue = before.turn_order_picker_queue
                if queue and queue[0] == cid:
                    slot = self._pick_turn_order_slot(before, cid)
                    engine.pick_turn_order_slot(before.round_state.officers.scheduler, cid, slot)
                    continue
                if not queue and cid not in before.planning_bids:
                    dec = Decision(before, cid)
                    answer = self.decide(dec)
                    try:
                        dec.submit(engine, answer)
                    except ValueError:
                        dec.submit(engine, dec._safe_fallback())
                    continue
            elif phase == Phase.COMBAT:
                acted = False
                for tid, sess in before.combat_sessions.items():
                    if cid in sess["participants"] and sess["stage"] == "setup" and cid not in sess["confirmed_countries"]:
                        if sess["participants"] == [cid]:
                            engine.combat_confirm(cid, tid, True)
                            engine.combat_auto_roll(tid)
                        else:
                            dec = Decision(before, cid, tid)
                            answer = self.decide(dec)
                            try:
                                dec.submit(engine, answer)
                            except ValueError:
                                dec.submit(engine, dec._safe_fallback())
                        acted = True
                        break
                if acted:
                    continue
            elif phase == Phase.PRODUCTION and not before.production_assigning and cid not in before.phase_confirmations:
                dec = Decision(before, cid)
                answer = self.decide(dec)
                try:
                    dec.submit(engine, answer)
                except ValueError:
                    dec.submit(engine, dec._safe_fallback())
                continue

            _manager_step(engine, cid, tree_rebase=True)
            if engine.state is before:
                return

    # ------------------------------------------------------------------
    # Tree 0: Turn Order Slot Selection
    # ------------------------------------------------------------------
    def _pick_turn_order_slot(self, state, cid: str) -> int:
        # In War Room, first mover can cut railways and alter pinning before defender reinforces.
        # Pick the earliest open slot whenever attacking, rescuing capital, or contesting border.
        open_slots = [i for i, occupant in enumerate(state.turn_order) if occupant is None]
        if not open_slots:
            return 0
        return open_slots[0]

    # ------------------------------------------------------------------
    # Tree 1: Strategic Planning (Surrender -> Threat Map -> Reorg -> Orders -> Oil Bid)
    # ------------------------------------------------------------------
    def _decide_planning(self, decision: Decision) -> dict:
        state = decision._state
        cid = decision._cid
        ctx = decision._context
        max_orders = int(ctx.get("max_orders", 9))
        max_bid = int(ctx.get("max_bid", 0))

        # Node 0: Surrender check
        if ctx.get("can_surrender"):
            ai_total, ai_army, enemy_total, capital_lost = _ai_strength_summary(state, cid)
            if (
                ai_army == 0
                or (ai_total <= 4 and ai_total * 3 <= enemy_total)
                or (capital_lost and ai_total * 2 <= enemy_total)
            ):
                self.last_trace.append("PLAN:surrender_hopeless")
                return {"surrender": True, "plan_note": "兵力悬殊且核心失守，决策树判定投降"}

        # Merge only when command tokens run out. Splitting every large stack
        # makes one attack consume two orders and crowds out the supporting aircraft.
        sandbox = GameEngine(state)
        reorg = []
        if not available_command_tokens(cid, UnitType.ARMY, state.units):
            by_tile = {}
            for (owner, uid), u in state.units.items():
                if owner == cid and u.unit_type == UnitType.ARMY:
                    by_tile.setdefault(u.tile_id, []).append((sum(u.strength.values()), uid))
            for tid, stacks in sorted(by_tile.items()):
                stacks.sort()
                if len(stacks) >= 2 and stacks[0][0] + stacks[1][0] <= MAX_UNIT_SIZE:
                    src, dst = stacks[0][1], stacks[1][1]
                    sandbox.merge_units(cid, src, dst)
                    reorg.append({"op": "merge", "from_unit_id": src, "to_unit_id": dst})
                    self.last_trace.append(f"REORG:merge@{tid}")
                    if len(reorg) >= 2:
                        break

        front = _FrontPlan(sandbox.state, cid, self.profile, max_orders, self.last_trace, self._rng)
        orders = front.orders_for_turn()
        reorg.extend(front.splits)
        oil_bid = self._choose_oil_bid(front, ctx, max_bid)
        plan = {
            "oil_bid": oil_bid,
            "orders": orders,
            "plan_note": f"DT[{self.profile.name}] bid={oil_bid} ord={len(orders)}",
        }
        if reorg:
            plan["reorg"] = reorg

        # Do not let a validation-only tie shuffle consume the real game's random stream.
        preview = replace(state, planning_bids={}, planning_orders={})
        decision.submit(GameEngine(preview), plan)
        return plan

    def _choose_oil_bid(self, front, ctx, max_bid):
        """Value initiative when the enemy can pin an attack or cut a reinforcement route."""
        if not max_bid or not front.orders:
            return 0
        emergency = front.pressure[front.home] > 0 or front.goal in front.attacks
        pins = sum(min(sum(front.friendly[t].values()), sum(front.enemy[t].values())) for t in front.attacks)
        high_stakes = emergency or pins >= 4 or front.rail_risk >= 4
        if not high_stakes and not (pins or front.rail_risk):
            return 0

        enemy_oil = ctx["nations"][front.foe]["stockpile"]["oil"]
        history = (ctx.get("memory") or {}).get("bids") or []
        revealed = [item[front.foe] for item in history[-3:]
                    if isinstance(item, dict) and type(item.get(front.foe)) is int]
        target = min(enemy_oil, max(revealed, default=enemy_oil)) + 1
        if emergency:
            return min(max_bid, target)
        if not high_stakes:
            return min(1, max_bid)
        budget = max(1, round(8 * self.profile.bid_aggression))
        if front.state.round_state.round_number == 1 and max_bid > enemy_oil:
            budget = max(budget, enemy_oil + 1)
        elif max_bid <= 2:
            budget = 1
        return min(budget, target, max_bid)

    # ------------------------------------------------------------------
    # Tree 2: Combat Stances (Zero-Air / Pure-Air / 30-Dice Cap / d12 Targeting)
    # ------------------------------------------------------------------
    def _decide_combat(self, battle: dict, cid: str, state) -> dict:
        counts = battle["forces"][cid]
        allowed = battle["allowed"]
        my_side = _side_of(cid)
        is_sea = bool(battle.get("is_sea", False))
        summary = battle.get("summary") or {}

        enemy_forces: Counter[str] = Counter()
        for p, cnts in battle["forces"].items():
            if _side_of(p) != my_side:
                enemy_forces.update(cnts)

        enemy_ftr = enemy_forces.get("ftr", 0)
        enemy_bmr = enemy_forces.get("bmr", 0)
        enemy_air = enemy_ftr + enemy_bmr
        enemy_surface_units = sum(v for k, v in enemy_forces.items() if k not in ("ftr", "bmr"))
        enemy_max_surface = int(summary.get("enemy_max_surface_dice", 0))
        my_units = int(summary.get("my_units", sum(counts.values())))
        enemy_units = int(summary.get("enemy_units", sum(enemy_forces.values())))

        tid = battle["tile_id"]
        tile = state.tiles[tid]
        own_tile = (battle.get("owner") == cid)
        valuable_own = own_tile and (tile.is_capital or tile.can_produce_units or tile.base_production.oil + tile.base_production.iron >= 2)

        stances: dict[str, dict[str, int]] = {}

        # Branch B: Pure enemy air raid (0 enemy surface units, >0 enemy air) -> 100% anti-air!
        if enemy_surface_units == 0 and enemy_air > 0:
            self.last_trace.append(f"COMBAT:{tid}:pure_aa")
            for troop, opts in allowed.items():
                n = counts[troop]
                if troop == "ftr" and "制空" in opts:
                    stances[troop] = {"制空": n}
                elif troop in ("art", "BB", "CV") and "防空" in opts:
                    stances[troop] = {"防空": n}
                elif troop == "arm" and "防御" in opts:
                    stances[troop] = {"防御": n}
                elif troop == "CR" and "护航" in opts:
                    stances[troop] = {"护航": n}
                elif troop == "inf" and "防御" in opts:
                    stances[troop] = {"防御": n}
                else:
                    stances[troop] = {opts[0]: n}
            return {"stances": stances}

        # Step 1: Bomber stance
        if "bmr" in allowed:
            n_bmr = counts["bmr"]
            opts = allowed["bmr"]
            if is_sea:
                stances["bmr"] = {opts[0]: n_bmr}
            else:
                can_bomb_value = (
                    not own_tile
                    and (tile.is_capital or tile.can_produce_units or tile.base_production.oil
                         or tile.base_production.iron or tile.base_production.osr)
                )
                urgent_ground = (enemy_surface_units and any(counts.get(k) for k in _LAND)
                                 and (tile.is_capital or (enemy_surface_units >= 4 and my_units <= enemy_units + 2)
                                      or any(by_tile.get(tid) for by_tile in state.pending_deployments.values())))
                if can_bomb_value and not urgent_ground and "战略轰炸" in opts and self.profile.bombing_bias >= 0.5:
                    stances["bmr"] = {"战略轰炸": n_bmr}
                elif "空地支援" in opts:
                    stances["bmr"] = {"空地支援": n_bmr}
                else:
                    stances["bmr"] = {opts[0]: n_bmr}

        # Step 2: Armor stance (evaluate before ftr/art so we know free AA dice from arm 防御)
        arm_aa_dice = 0
        if "arm" in allowed:
            n_arm = counts["arm"]
            opts = allowed["arm"]
            # Estimate base surface dice assuming arm=防御 (2 dice each)
            base_surface = (
                counts.get("inf", 0) * 1
                + counts.get("art", 0) * 2
                + n_arm * 2
                + counts.get("ftr", 0) * (3 if enemy_air == 0 else 1)
                + (counts.get("bmr", 0) * 4 if stances.get("bmr", {}).get("空地支援") else 0)
            )
            enemy_is_inf_swarm = enemy_surface_units > 0 and (enemy_forces.get("inf", 0) / enemy_surface_units) >= 0.65
            prefer_def = (
                base_surface >= 26  # avoid wasting attack dice over 30-dice cap
                or n_arm <= 2  # keep small armor tokens durable (3 HP + free heal)
                or enemy_is_inf_swarm
                or enemy_air >= 3
                or (enemy_max_surface >= 14 and my_units <= enemy_units)
            )
            if prefer_def and "防御" in opts:
                stances["arm"] = {"防御": n_arm}
                arm_aa_dice = n_arm
            elif "进攻" in opts:
                stances["arm"] = {"进攻": n_arm}
            else:
                stances["arm"] = {opts[0]: n_arm}

        # Step 3: Fighters & Artillery (Branch A: enemy_air == 0 vs Mixed air-ground)
        if "ftr" in allowed:
            n_ftr = counts["ftr"]
            opts = allowed["ftr"]
            surf_stance = "对海" if is_sea else "对地"
            if enemy_air == 0 and surf_stance in opts:
                stances["ftr"] = {surf_stance: n_ftr}
            elif "制空" in opts and surf_stance in opts:
                # Target roughly 3-5 AA dice per enemy plane (ftr 3/12, bmr 2/12) minus arm AA.
                desired_aa = enemy_ftr * 3 + enemy_bmr * (4 if valuable_own else 2) - arm_aa_dice
                cap = min(n_ftr, max(1 if enemy_air >= 2 or valuable_own else 0, (desired_aa + 2) // 3))
                # Don't starve ground combat if enemy only has 1 plane and we have >=3 fighters.
                if enemy_air == 1 and n_ftr >= 3 and not valuable_own:
                    cap = min(cap, 1)
                alloc = {}
                if cap > 0:
                    alloc["制空"] = cap
                if n_ftr - cap > 0:
                    alloc[surf_stance] = n_ftr - cap
                stances["ftr"] = alloc
            else:
                stances["ftr"] = {opts[0]: n_ftr}

        if "art" in allowed:
            n_art = counts["art"]
            opts = allowed["art"]
            if enemy_air == 0 and "对地" in opts:
                stances["art"] = {"对地": n_art}
            elif "防空" in opts and "对地" in opts:
                ftr_aa = stances.get("ftr", {}).get("制空", 0) * 3
                need_more_aa = (enemy_air >= 2 and (ftr_aa + arm_aa_dice) < enemy_air * 4) or (enemy_bmr >= 1 and valuable_own)
                if need_more_aa:
                    stances["art"] = {"防空": n_art}
                else:
                    stances["art"] = {"对地": n_art}
            else:
                stances["art"] = {opts[0]: n_art}

        # Step 4: Infantry stance (preserve 2-HP repairable inf unless clear mop-up)
        if "inf" in allowed:
            n_inf = counts["inf"]
            opts = allowed["inf"]
            my_surf_est = (
                stances.get("arm", {}).get("进攻", 0) * 4
                + stances.get("arm", {}).get("防御", 0) * 2
                + stances.get("art", {}).get("对地", 0) * 2
                + stances.get("art", {}).get("防空", 0) * 1
                + stances.get("ftr", {}).get("对地", 0) * 3
                + stances.get("bmr", {}).get("空地支援", 0) * 4
                + n_inf
            )
            mop_up = (
                enemy_max_surface < 8
                and my_surf_est < 26
                and (my_surf_est >= enemy_max_surface * 1.4 or enemy_units <= 2)
            )
            if mop_up and "进攻" in opts:
                stances["inf"] = {"进攻": n_inf}
            elif "防御" in opts:
                stances["inf"] = {"防御": n_inf}
            else:
                stances["inf"] = {opts[0]: n_inf}

        # Step 5: Naval units
        has_cap_ship = counts.get("BB", 0) + counts.get("CV", 0) > 0
        for troop in ("BB", "CV", "CR", "SS"):
            if troop not in allowed:
                continue
            n = counts[troop]
            opts = allowed[troop]
            if troop == "CR":
                if (has_cap_ship or enemy_air >= 2) and "护航" in opts:
                    stances[troop] = {"护航": n}
                elif "进攻" in opts:
                    stances[troop] = {"进攻": n}
                else:
                    stances[troop] = {opts[0]: n}
            elif troop in ("BB", "CV"):
                if enemy_air >= 2 and "防空" in opts:
                    stances[troop] = {"防空": n}
                elif "进攻" in opts:
                    stances[troop] = {"进攻": n}
                else:
                    stances[troop] = {opts[0]: n}
            else:
                stances[troop] = {opts[0]: n}

        # Fill any unexpected troop types safely
        for troop, opts in allowed.items():
            if troop not in stances:
                stances[troop] = {opts[0]: counts[troop]}

        if not is_sea and enemy_surface_units and (counts.get("ftr") or counts.get("bmr")):
            _coordinate_ground_fire(stances, counts, enemy_air)
        self.last_trace.append(f"COMBAT:{tid}:mixed")
        return {"stances": stances}

    # ------------------------------------------------------------------
    # Tree 3: Production & Anti-Bombing Placement
    # ------------------------------------------------------------------
    def _decide_production(self, state, context: dict, unit_costs: dict, cid: str) -> dict:
        nation = context["nations"][cid]
        stock = dict(nation["stockpile"])
        exp_inc = nation["expected_income"]
        sites: dict[str, int] = dict(context["sites"])
        can_spend_oil = bool(context["can_spend_oil"])
        max_relief = int(context["max_relief"])

        # Node 0: Stress relief (prioritize OSR; avoid burning oil/iron unless urgent)
        payment: dict[str, int] = {}
        stress = int(nation["stress"])
        p_limit = int(nation["pressure_limit"])
        status_val = nation["status"]
        urgent_relief = stress >= p_limit or (status_val != CountryStatus.START.value and stress >= max(1, p_limit - 1))
        normal_relief = stress >= max(1, p_limit - 1) and stock["osr"] >= RELIEF_TOTAL_COST

        if max_relief > 0 and (normal_relief or urgent_relief):
            need = RELIEF_TOTAL_COST
            if stock["osr"] >= need:
                payment["osr"] = need
                stock["osr"] -= need
                self.last_trace.append("PROD:relief_osr")
            elif urgent_relief:
                keys = ("osr", "iron", "oil") if can_spend_oil else ("osr", "iron")
                avail = sum(stock[k] for k in keys)
                if avail >= need:
                    rem = need
                    for k in keys:
                        take = min(stock[k], rem)
                        if take:
                            payment[k] = take
                            stock[k] -= take
                            rem -= take
                    self.last_trace.append("PROD:relief_urgent")

        # Node 1: Oil reserve (full-capacity first! only reserve 1 oil if next income is very low)
        reserve_oil = 0
        if not can_spend_oil:
            reserve_oil = stock["oil"]
            stock["oil"] = 0
        elif exp_inc["oil"] <= 2 and stock["oil"] >= 2:
            reserve_oil = 1
            stock["oil"] -= 1

        # Node 2: On-map inventory & target composition
        my_totals: Counter[str] = Counter()
        enemy_totals: Counter[str] = Counter()
        enemy_bmr_tiles: set[str] = set()
        for (owner, _uid), u in state.units.items():
            if owner == cid:
                my_totals.update(u.strength)
            elif are_enemies(cid, owner, pact_active=state.pact_active):
                enemy_totals.update(u.strength)
                if u.strength.get("bmr", 0) > 0:
                    enemy_bmr_tiles.add(u.tile_id)
        for pending in state.pending_deployments.get(cid, {}).values():
            my_totals.update(pending)

        my_ftr = my_totals["ftr"]
        my_bmr = my_totals["bmr"]
        my_art = my_totals["art"]
        my_army_tot = my_totals["inf"] + my_totals["art"] + my_totals["arm"]
        enemy_air = enemy_totals["ftr"] + enemy_totals["bmr"]
        enemy_has_bmr = enemy_totals["bmr"] > 0

        total_cap = sum(sites.values())
        build_queue: list[str] = []

        def _can_afford(troop: str) -> bool:
            price = unit_costs.get(troop)
            return bool(price) and all(stock[k] >= v for k, v in price.items())

        def _buy(troop: str) -> bool:
            if len(build_queue) >= total_cap or not _can_afford(troop):
                return False
            for k, v in unit_costs[troop].items():
                stock[k] -= v
            build_queue.append(troop)
            return True

        # 2a. Emergency air defense: only build 1 ftr ahead of arm when air is zero/severely outmatched,
        #     or for air_raider archetype with ample oil — never starve core armor production!
        desired_ftr = int(round(enemy_air * self.profile.air_parity_ratio)) if enemy_air > 0 else (2 if self.profile.name == "air_raider" else 0)
        ftr_built = 0
        urgent_ftr = (my_ftr == 0 and enemy_air > 0) or (my_ftr + 3 <= enemy_air and stock["oil"] >= 5)
        raider_ftr = self.profile.name == "air_raider" and my_ftr < desired_ftr and stock["oil"] >= 4
        if (urgent_ftr or raider_ftr) and _buy("ftr"):
            ftr_built += 1

        # 2b. Optional bomber for air_raider archetype when air is secure and oil >= 4
        if self.profile.name == "air_raider" and my_bmr < 2 and my_ftr + ftr_built >= enemy_totals["ftr"] and stock["oil"] >= 4:
            _buy("bmr")

        # 2c. Core armor spam (top priority for oil+iron!)
        while _buy("arm"):
            pass

        # 2d. Spend leftover oil (e.g. when iron is odd/low) on fighters if still below parity
        while my_ftr + ftr_built < desired_ftr and ftr_built < 2 and _buy("ftr"):
            ftr_built += 1

        # 2e. Strict artillery cap (only 1-2 if under cap ratio and leftover iron >= 2)
        max_art_total = max(2, int((my_army_tot + len(build_queue)) * self.profile.art_cap_ratio))
        art_built = 0
        while (my_art + art_built) < max_art_total and art_built < 2 and _buy("art"):
            art_built += 1

        # 2f. Fill remaining OSR & factory slots with infantry meatshield
        while _buy("inf"):
            pass

        # Node 3: Factory Placement Tree (Anti-Bombing + Frontline Logistics)
        owners = {tid: _tile_owner(state, tid) for tid in state.tiles}
        enemy_tiles = [
            tid for tid, ow in owners.items()
            if ow not in (None, cid) and are_enemies(cid, ow, pact_active=state.pact_active)
        ]
        dist_to_enemy = _bfs_distances(state.tiles, enemy_tiles)
        bmr_dist = _bfs_distances(state.tiles, sorted(enemy_bmr_tiles), land_only=False) if enemy_bmr_tiles else {}

        aa_on_tile: Counter[str] = Counter()
        for (owner, _uid), u in state.units.items():
            if owner == cid:
                aa_on_tile[u.tile_id] += u.strength.get("ftr", 0) * 3 + u.strength.get("art", 0) * 2 + u.strength.get("arm", 0)

        def _site_rank(tid: str, high_value: bool) -> tuple:
            tile = state.tiles[tid]
            d_en = dist_to_enemy.get(tid, 99)
            in_bmr_range = enemy_has_bmr and bmr_dist.get(tid, 99) <= 2
            exposed_to_bmr = in_bmr_range and aa_on_tile[tid] < 4 and not tile.is_capital
            has_working_rail = bool(state.railways.get(tid)) and tile.railway_usable
            if high_value:
                # High-value arm/ftr/bmr: avoid unguarded frontline factories under bomber threat; prefer capital & railed hubs.
                return (
                    1 if exposed_to_bmr else 0,
                    0 if tile.is_capital else 1,
                    0 if has_working_rail else 1,
                    d_en if d_en <= 3 else 10 + d_en,
                    tid,
                )
            # Cheap inf/art: prefer safe frontline/staging factories with working rail, avoid isolated backwaters.
            return (
                0 if has_working_rail else 1,
                0 if d_en <= 2 else 1,
                d_en,
                0 if tile.is_capital else 1,
                tid,
            )

        allocations: dict[str, dict[str, int]] = {}
        remaining_cap = dict(sites)
        high_val_units = [u for u in build_queue if u in ("bmr", "ftr", "arm")]
        low_val_units = [u for u in build_queue if u not in ("bmr", "ftr", "arm")]

        for troop in high_val_units:
            avail_sites = [tid for tid, cap in remaining_cap.items() if cap > 0]
            if not avail_sites:
                break
            best = min(avail_sites, key=lambda t: _site_rank(t, high_value=True))
            allocations.setdefault(best, {})[troop] = allocations.get(best, {}).get(troop, 0) + 1
            remaining_cap[best] -= 1

        for troop in low_val_units:
            avail_sites = [tid for tid, cap in remaining_cap.items() if cap > 0]
            if not avail_sites:
                break
            best = min(avail_sites, key=lambda t: _site_rank(t, high_value=False))
            allocations.setdefault(best, {})[troop] = allocations.get(best, {}).get(troop, 0) + 1
            remaining_cap[best] -= 1

        leftover = sum(stock.values()) + reserve_oil
        reason = ""
        if leftover > 0:
            reason = "保留1油应急或零头不足造兵。" if reserve_oil else "剩余零头不足以再造单位或受产能限制。"

        self.last_trace.append(f"PROD:built={len(build_queue)}")
        return {
            "allocations": allocations,
            "relief_payment": payment,
            "reserve_reason": reason,
        }


def play_eastern_front_match(
    ger_bot: DecisionTreeOpponent | None,
    sov_bot: DecisionTreeOpponent | None,
    *,
    max_rounds: int = 12,
) -> dict:
    """Run a fast headless Eastern Front match between two opponents (None = default offline AI).

    Useful for RL evaluation, opponent pool benchmarking, and regression testing.
    """
    from ..game.phases import OfficerAssignments
    from ..scenarios import get_data_dir

    officers = OfficerAssignments(scheduler="p_ger")
    engine = GameEngine.from_scenario(
        {"GER": "p_ger", "SOV": "p_sov"},
        officers,
        scenario_path=get_data_dir() / "eastern_front.json",
    )

    from .manager import advance as _offline_advance

    scheduler = officers.scheduler
    steps = 0
    while not engine.state.game_winner and engine.state.round_state.round_number <= max_rounds and steps < 4000:
        before = engine.state
        phase = before.round_state.phase
        if phase == Phase.ECONOMY:
            engine.settle_economy(scheduler, expected_round=before.round_state.round_number)
            steps += 1
            continue
        if phase == Phase.COMBAT:
            if not before.combat_sessions:
                open_conflicts = sorted(
                    tid for tid, t in before.tiles.items()
                    if t.in_conflict and not t.conflict_flipped
                )
                if open_conflicts:
                    engine.combat_open_session(open_conflicts[0])
                    steps += 1
                    continue
        for cid, bot in (("GER", ger_bot), ("SOV", sov_bot)):
            if engine.state.game_winner:
                break
            if bot is None:
                _offline_advance(engine, cid)
            else:
                bot.act(engine, cid)
        if not engine.state.game_winner and engine.state.round_state.phase == Phase.COMBAT:
            # In AI-vs-AI headless mode, scheduler advances combat rolls/finalization once both sides are ready.
            for tid, sess in list(engine.state.combat_sessions.items()):
                stage = sess["stage"]
                if stage == "done":
                    if sess.get("controller_candidates"):
                        engine.combat_select_controller(tid, sess["controller_candidates"][0])
                    else:
                        try:
                            engine.combat_finalize(tid)
                        except ValueError:
                            pass
                elif stage != "setup":
                    has_pending = (
                        bool(sess.get("pending_escort_target"))
                        or bool(sess.get("pending_bombing"))
                        or any(int(v) > 0 for v in (sess.get("pending_bombing_black") or {}).values())
                        or any(any(int(v) > 0 for v in side_hits.values()) for side_hits in (sess.get("pending_hits") or {}).values())
                    )
                    if not has_pending:
                        try:
                            engine.combat_roll_or_advance(tid)
                            engine.combat_auto_roll(tid)
                        except ValueError:
                            pass
        steps += 1
        if engine.state is before:
            break

    st = engine.state
    totals = {cid: 0 for cid in st.countries}
    for (owner, _), u in st.units.items():
        if owner in totals:
            totals[owner] += sum(u.strength.values())
    vps = {
        cid: sum(st.tiles[tid].victory_points for tid in c.tile_ids if tid in st.tiles)
        for cid, c in st.countries.items()
    }
    return {
        "winner": st.game_winner or "timeout",
        "reason": st.game_over_reason or "",
        "round": st.round_state.round_number,
        "units": totals,
        "vp": vps,
        "steps": steps,
    }
