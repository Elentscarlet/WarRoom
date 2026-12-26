"""Fast, zero-LLM tactical decision-tree opponent for War Room RL training & arena evaluation.

Integrates directly with `GameEngine`, `Decision`, and `ai.manager.advance`:
- Millisecond-level decisions across `PLANNING`, `COMBAT`, and `PRODUCTION`
- 100% rule-compliant (atomic sandbox verification guarantees zero illegal orders)
- Supports parameterized `StrategyProfile` presets and seeded jitter for RL opponent pools
"""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass, field
import random
from typing import Mapping

from ..game.combat_session import _side_of
from ..game.engine import GameEngine
from ..game.models import CountryStatus, UnitType, available_command_tokens
from ..game.movement import are_enemies, find_movement_route, _required_pinned_troops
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
    # Minimum ratio (attack_power / defense_power) to launch a main offensive.
    attack_ratio: float = 1.15
    # Maximum fraction of oil stockpile willing to spend on a critical bid.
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

            _manager_step(engine, cid)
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

        # Node 1: Graph & threat intelligence
        owners = {tid: _tile_owner(state, tid) for tid in state.tiles}
        my_capitals = [tid for tid, t in state.tiles.items() if t.is_capital and owners.get(tid) == cid]
        enemy_capitals = [
            tid for tid, t in state.tiles.items()
            if t.is_capital and owners.get(tid) not in (None, cid) and are_enemies(cid, owners[tid], pact_active=state.pact_active)
        ]
        enemy_tiles = [
            tid for tid, ow in owners.items()
            if ow not in (None, cid) and are_enemies(cid, ow, pact_active=state.pact_active)
        ]

        dist_to_my_cap = _bfs_distances(state.tiles, my_capitals)
        dist_to_enemy_cap = _bfs_distances(state.tiles, enemy_capitals)
        dist_to_enemy = _bfs_distances(state.tiles, enemy_tiles)

        my_army_on: Counter[str] = Counter()
        my_power_on: Counter[str] = Counter()
        enemy_army_on: Counter[str] = Counter()
        enemy_power_on: Counter[str] = Counter()
        enemy_air_on: Counter[str] = Counter()
        enemy_bmr_tiles: set[str] = set()
        my_air_on: Counter[str] = Counter()

        for (owner, _uid), u in state.units.items():
            cnt = sum(u.strength.values())
            if cnt <= 0:
                continue
            tid = u.tile_id
            if owner == cid:
                if u.unit_type == UnitType.ARMY:
                    my_army_on[tid] += cnt
                    my_power_on[tid] += _stack_surface_power(u.strength)
                elif u.unit_type == UnitType.AIR_FORCE:
                    my_air_on[tid] += cnt
            elif are_enemies(cid, owner, pact_active=state.pact_active):
                if u.unit_type == UnitType.ARMY:
                    enemy_army_on[tid] += cnt
                    enemy_power_on[tid] += _stack_surface_power(u.strength)
                elif u.unit_type == UnitType.AIR_FORCE:
                    enemy_air_on[tid] += cnt
                    if u.strength.get("bmr", 0) > 0:
                        enemy_bmr_tiles.add(tid)

        # Compute enemy bombers' 2-step threat envelope and adjacent enemy ground pressure.
        bmr_dist = _bfs_distances(state.tiles, sorted(enemy_bmr_tiles), land_only=False) if enemy_bmr_tiles else {}
        adj_enemy_power: dict[str, float] = {}
        for tid, tile in state.tiles.items():
            if tile.is_sea:
                continue
            pressure = enemy_power_on[tid]
            for nb in tile.neighbor_ids:
                if nb in state.tiles and not state.tiles[nb].is_sea:
                    # Discount pinned enemy armies slightly.
                    free_ratio = max(0.0, (enemy_army_on[nb] - my_army_on[nb]) / max(1, enemy_army_on[nb]))
                    pressure += enemy_power_on[nb] * free_ratio * 0.85
            adj_enemy_power[tid] = pressure

        # Node 2: Pre-movement reorganization (merge to free tokens / split large stacks for multi-tasking)
        sandbox = GameEngine(state)
        reorg: list[dict] = []
        aliases: dict[str, str] = {}
        alias_seq = 0

        avail_army_tokens = available_command_tokens(cid, UnitType.ARMY, sandbox.state.units)
        merged_tiles: set[str] = set()
        if avail_army_tokens == 0:
            # Merge small same-tile friendly armies only when completely out of command tokens.
            by_tile: dict[str, list[tuple[int, str]]] = {}
            for (owner, uid), u in sandbox.state.units.items():
                tot = sum(u.strength.values())
                if owner == cid and u.unit_type == UnitType.ARMY and tot > 0:
                    by_tile.setdefault(u.tile_id, []).append((tot, uid))
            for tid, stacks in sorted(by_tile.items()):
                if len(stacks) < 2:
                    continue
                stacks.sort()
                if stacks[0][0] + stacks[1][0] <= MAX_UNIT_SIZE:
                    src_uid, dst_uid = stacks[0][1], stacks[1][1]
                    try:
                        sandbox.merge_units(cid, src_uid, dst_uid)
                        reorg.append({"op": "merge", "from_unit_id": src_uid, "to_unit_id": dst_uid})
                        merged_tiles.add(tid)
                        avail_army_tokens += 1
                        self.last_trace.append(f"REORG:merge@{tid}")
                        if len(reorg) >= 3 or avail_army_tokens >= 2:
                            break
                    except ValueError:
                        pass

        # Split large frontline/capital stacks when leaving 1-2 inf garrison unlocks a clean strike/reinforce.
        # Only split tiles that currently have a single friendly army stack so mid-PLANNING save/reload stays idempotent.
        if avail_army_tokens >= 2 and self.profile.split_aggressiveness >= 0.45:
            army_stacks_per_tile: Counter[str] = Counter(
                u.tile_id
                for (ow, _), u in sandbox.state.units.items()
                if ow == cid and u.unit_type == UnitType.ARMY and sum(u.strength.values()) > 0
            )
            for (owner, uid), u in sorted(list(sandbox.state.units.items())):
                if len(reorg) >= 5 or avail_army_tokens <= 1:
                    break
                if owner != cid or u.unit_type != UnitType.ARMY:
                    continue
                tot = sum(u.strength.values())
                tid = u.tile_id
                if tot < 5 or state.tiles[tid].is_sea or army_stacks_per_tile[tid] != 1 or tid in merged_tiles:
                    continue
                # Split if stack is on own capital or threatened frontline with >=2 inf and >=2 mobile hitters.
                is_cap = tid in my_capitals
                under_threat = adj_enemy_power.get(tid, 0.0) > 0.0
                inf_cnt = u.strength.get("inf", 0)
                arm_cnt = u.strength.get("arm", 0)
                art_cnt = u.strength.get("art", 0)
                if not (is_cap or under_threat):
                    continue
                if inf_cnt >= 2 and (arm_cnt + inf_cnt + art_cnt) >= 5:
                    # Keep 1-2 inf (and at most 1 art) as garrison; split strike corps (arm + surplus inf).
                    keep_inf = 2 if (is_cap or adj_enemy_power.get(tid, 0.0) >= 6.0) else 1
                    send_strength: dict[str, int] = {}
                    if arm_cnt > 0:
                        send_strength["arm"] = arm_cnt
                    if inf_cnt - keep_inf > 0:
                        send_strength["inf"] = inf_cnt - keep_inf
                    if art_cnt >= 2:
                        send_strength["art"] = 1
                    send_tot = sum(send_strength.values())
                    if 2 <= send_tot <= tot - 1:
                        alias_seq += 1
                        alias_name = f"s{alias_seq}"
                        before_ids = {k[1] for k in sandbox.state.units if k[0] == cid}
                        try:
                            sandbox.split_unit(cid, uid, send_strength)
                            after_ids = {k[1] for k in sandbox.state.units if k[0] == cid}
                            created = sorted(after_ids - before_ids)
                            if len(created) == 1:
                                aliases[alias_name] = created[0]
                                reorg.append({"op": "split", "unit_id": uid, "strength": send_strength, "as": alias_name})
                                avail_army_tokens -= 1
                                self.last_trace.append(f"REORG:split@{tid}->{alias_name}")
                        except ValueError:
                            pass

        # Map real unit_id -> output id (alias if created by split, else raw uid)
        real_to_ref: dict[str, str] = {real_id: al for al, real_id in aliases.items()}
        work_state = sandbox.state

        # Recompute post-reorg mobile army/air units
        orders: list[dict] = []
        used_uids: set[str] = set()
        committed_to: Counter[str] = Counter()
        committed_power: Counter[str] = Counter()
        remaining_guard: Counter[str] = Counter()
        for (owner, _uid), u in work_state.units.items():
            if owner == cid and u.unit_type == UnitType.ARMY:
                remaining_guard[u.tile_id] += sum(u.strength.values())

        def _can_move_unit(uid: str, dest: str) -> bool:
            if uid in used_uids or len(orders) >= max_orders:
                return False
            u = work_state.units.get((cid, uid))
            if u is None or sum(u.strength.values()) <= 0:
                return False
            if u.unit_type == UnitType.ARMY and dest == u.tile_id:
                return False
            try:
                path, _ = find_movement_route(
                    cid,
                    u,
                    dest,
                    work_state.countries,
                    work_state.tiles,
                    work_state.units,
                    work_state.railways,
                    pact_active=work_state.pact_active,
                    scenario_id=work_state.scenario_id,
                )
            except ValueError:
                return False
            if not path:
                return False
            if len(path) >= 2:
                pinned = _required_pinned_troops(
                    u,
                    cid,
                    work_state.tiles[u.tile_id],
                    work_state.units,
                    pact_active=work_state.pact_active,
                    next_tile=work_state.tiles[path[1]],
                    countries=work_state.countries,
                )
                if pinned >= sum(u.strength.values()):
                    return False
            return True

        def _assign_order(uid: str, dest: str, reason: str) -> bool:
            if not _can_move_unit(uid, dest):
                return False
            u = work_state.units[(cid, uid)]
            orders.append({"unit_id": real_to_ref.get(uid, uid), "to_tile_id": dest})
            used_uids.add(uid)
            if u.unit_type == UnitType.ARMY:
                cnt = sum(u.strength.values())
                remaining_guard[u.tile_id] -= cnt
                committed_to[dest] += cnt
                committed_power[dest] += _stack_surface_power(u.strength)
            self.last_trace.append(f"ORD:{reason}:{u.tile_id}->{dest}")
            return True

        my_armies = [
            (uid, u)
            for (owner, uid), u in sorted(work_state.units.items())
            if owner == cid and u.unit_type == UnitType.ARMY and sum(u.strength.values()) > 0
        ]
        my_airs = [
            (uid, u)
            for (owner, uid), u in sorted(work_state.units.items())
            if owner == cid and u.unit_type == UnitType.AIR_FORCE and sum(u.strength.values()) > 0
        ]

        # Node 3A (Priority 1): Capital & Dist-1 Gateway Emergency Defense
        critical_def_tiles: list[tuple[float, str]] = []
        for tid in sorted(work_state.tiles):
            if owners.get(tid) != cid or work_state.tiles[tid].is_sea:
                continue
            d_cap = dist_to_my_cap.get(tid, 99)
            threat = adj_enemy_power.get(tid, 0.0)
            if threat <= 0:
                continue
            deficit = threat - (my_power_on[tid] + committed_power[tid])
            if d_cap == 0 and deficit > -2.0:
                critical_def_tiles.append((100.0 + deficit, tid))
            elif d_cap == 1 and deficit > 1.5 and _tile_value(work_state, tid, cid) >= 8.0:
                critical_def_tiles.append((60.0 + deficit + _tile_value(work_state, tid, cid), tid))
        critical_def_tiles.sort(reverse=True)

        emergency_turn = False
        for _, def_tid in critical_def_tiles[:2]:
            emergency_turn = emergency_turn or (def_tid in my_capitals)
            # Pull rear/less-threatened armies (preferring railway moves) into def_tid.
            candidates = []
            for uid, u in my_armies:
                if uid in used_uids or u.tile_id == def_tid:
                    continue
                if u.tile_id in my_capitals and adj_enemy_power.get(u.tile_id, 0.0) > 0:
                    continue
                if not _can_move_unit(uid, def_tid):
                    continue
                # Don't strip a tile that itself is under heavy attack.
                if adj_enemy_power.get(u.tile_id, 0.0) > 0 and remaining_guard[u.tile_id] - sum(u.strength.values()) < 2:
                    continue
                candidates.append((_stack_surface_power(u.strength), uid))
            for _, uid in sorted(candidates, reverse=True):
                if my_power_on[def_tid] + committed_power[def_tid] >= adj_enemy_power[def_tid] * 1.15:
                    break
                _assign_order(uid, def_tid, "rescue")

        # Node 3B (Priority 2): Concentrated Main Strike(s) & Opportunistic Empty-Tile Snipes
        strike_targets: list[tuple[float, str, list[tuple[float, str]]]] = []
        for dest in sorted(enemy_tiles):
            tile = work_state.tiles[dest]
            if tile.is_sea:
                continue
            attackers: list[tuple[float, str]] = []
            for uid, u in my_armies:
                if uid in used_uids:
                    continue
                # Never leave own capital completely empty if enemy is adjacent.
                if u.tile_id in my_capitals and adj_enemy_power.get(u.tile_id, 0.0) > 0:
                    if remaining_guard[u.tile_id] - sum(u.strength.values()) < 2:
                        continue
                # Only consider 1-step attacks into enemy territory.
                if dest not in work_state.tiles[u.tile_id].neighbor_ids:
                    continue
                if not _can_move_unit(uid, dest):
                    continue
                pwr = _stack_surface_power(u.strength)
                attackers.append((pwr, uid))
            if not attackers:
                continue
            attackers.sort(reverse=True)
            total_atk = sum(p for p, _ in attackers)
            # Estimate nearby friendly air boost (within 2 steps of dest)
            air_boost = sum(
                _stack_surface_power(u.strength) * 0.7
                for _uid, u in my_airs
                if dest in _bfs_distances(work_state.tiles, [u.tile_id], land_only=False)
                and _bfs_distances(work_state.tiles, [u.tile_id], land_only=False)[dest] <= 2
            )
            def_pwr = enemy_power_on[dest]
            val = _tile_value(work_state, dest, cid)
            # Bonus for tiles close to enemy capital
            cap_bonus = max(0.0, 10.0 - 3.0 * dist_to_enemy_cap.get(dest, 5))
            jitter = self._rng.uniform(-1.5, 1.5) * self.profile.epsilon if self.profile.epsilon > 0 else 0.0

            if def_pwr <= 0.01:
                # Empty enemy tile: high value low-cost snipe!
                score = 45.0 + val * 1.4 + cap_bonus + jitter
                strike_targets.append((score, dest, [attackers[-1]]))  # smallest valid stack suffices
            else:
                ratio = (total_atk + air_boost * 0.65) / max(1.0, def_pwr)
                if ratio >= self.profile.attack_ratio:
                    score = val * 1.3 + cap_bonus + (ratio - 1.0) * 14.0 + jitter
                    strike_targets.append((score, dest, attackers))

        strike_targets.sort(reverse=True)
        main_battle_tiles: list[str] = []
        for _score, dest, cand_attackers in strike_targets:
            if len(orders) >= max_orders:
                break
            def_pwr = enemy_power_on[dest]
            need_pwr = max(2.5, def_pwr * 1.65) if def_pwr > 0 else 1.0
            picked_any = False
            for _pwr, uid in cand_attackers:
                if uid in used_uids or len(orders) >= max_orders:
                    continue
                u = work_state.units[(cid, uid)]
                # Keep at least 1 defender on a high-value threatened tile unless overwhelming.
                if (
                    adj_enemy_power.get(u.tile_id, 0.0) > 0
                    and remaining_guard[u.tile_id] - sum(u.strength.values()) == 0
                    and u.tile_id in my_capitals
                ):
                    continue
                if _assign_order(uid, dest, "snipe" if def_pwr <= 0 else "strike"):
                    picked_any = True
                    if committed_power[dest] >= need_pwr:
                        break
            if picked_any:
                main_battle_tiles.append(dest)
                if len(main_battle_tiles) >= 3:
                    break

        # Node 3C (Priority 3): Rear-to-Front Railway Mobilization (never let rear armies sit idle!)
        staging_tiles = [
            tid for tid in sorted(work_state.tiles)
            if owners.get(tid) == cid
            and not work_state.tiles[tid].is_sea
            and not work_state.tiles[tid].in_conflict
            and dist_to_enemy.get(tid, 99) == 1
        ]
        # Rank staging tiles by proximity to enemy capital, tile value, and current threat.
        staging_tiles.sort(
            key=lambda t: (
                -(adj_enemy_power.get(t, 0.0) * 1.5 + _tile_value(work_state, t, cid) - 2.0 * dist_to_enemy_cap.get(t, 5)),
                t,
            )
        )
        for uid, u in my_armies:
            if uid in used_uids or len(orders) >= max_orders:
                continue
            src = u.tile_id
            d_en = dist_to_enemy.get(src, 99)
            if d_en <= 1:
                continue  # already on frontline
            if src in my_capitals and adj_enemy_power.get(src, 0.0) > 0 and remaining_guard[src] - sum(u.strength.values()) < 2:
                continue
            # Prefer railway jump directly to top frontline staging tile.
            moved = False
            for target in staging_tiles:
                if _assign_order(uid, target, "rail_front"):
                    moved = True
                    break
            if not moved:
                # Step 1 land tile closer to nearest enemy (or enemy capital).
                nbs = [
                    nb for nb in work_state.tiles[src].neighbor_ids
                    if nb in work_state.tiles
                    and not work_state.tiles[nb].is_sea
                    and owners.get(nb) == cid
                    and dist_to_enemy.get(nb, 99) < d_en
                ]
                nbs.sort(key=lambda nb: (dist_to_enemy.get(nb, 99), dist_to_enemy_cap.get(nb, 99), nb))
                for nb in nbs:
                    if _assign_order(uid, nb, "march_front"):
                        break

        # Node 3D (Priority 4): Air Force Deployment (Capital CAP / Bomber Raid / Close Air Support)
        active_conflicts = [tid for tid, t in work_state.tiles.items() if t.in_conflict and not t.is_sea]
        battle_candidates = list(dict.fromkeys(main_battle_tiles + active_conflicts + [t for _, t in critical_def_tiles]))

        # Count how many fighters to reserve on own capital/key factory against enemy bombers.
        cap_aa_need = 0
        cap_guard_tile = my_capitals[0] if my_capitals else ""
        if cap_guard_tile and bmr_dist.get(cap_guard_tile, 99) <= 2:
            cap_aa_need = min(2, len(enemy_bmr_tiles))
        cap_ftr_assigned = 0

        for uid, u in my_airs:
            if uid in used_uids or len(orders) >= max_orders:
                continue
            air_dist = _bfs_distances(work_state.tiles, [u.tile_id], land_only=False)
            reachable = [tid for tid, d in air_dist.items() if d <= 2 and not work_state.tiles[tid].is_sea]
            has_bmr = u.strength.get("bmr", 0) > 0
            has_ftr = u.strength.get("ftr", 0) > 0

            # Sub-tree 4a: Keep CAP fighters on own capital when enemy bomber is within 2 steps.
            if (
                has_ftr
                and not has_bmr
                and cap_aa_need > cap_ftr_assigned
                and cap_guard_tile in reachable
            ):
                if u.tile_id != cap_guard_tile:
                    if _assign_order(uid, cap_guard_tile, "air_cap"):
                        cap_ftr_assigned += u.strength.get("ftr", 0)
                        continue
                else:
                    cap_ftr_assigned += u.strength.get("ftr", 0)
                    continue

            # Sub-tree 4b: Strategic bombing raid if bomber-heavy & safe enemy high-value factory/capital.
            if has_bmr and self.profile.bombing_bias >= 0.5:
                bomb_targets = []
                for tid in reachable:
                    if owners.get(tid) in (None, cid) or not are_enemies(cid, owners[tid], pact_active=state.pact_active):
                        continue
                    t = work_state.tiles[tid]
                    if not (t.is_capital or t.can_produce_units or t.base_production.oil + t.base_production.iron >= 2):
                        continue
                    if t.bomb_tokens >= 3:
                        continue
                    # Avoid flying bombers into heavy enemy CAP/AA.
                    if enemy_air_on[tid] >= 2:
                        continue
                    bomb_score = _tile_value(work_state, tid, cid) - enemy_air_on[tid] * 8.0
                    bomb_targets.append((bomb_score, tid))
                bomb_targets.sort(reverse=True)
                if bomb_targets and bomb_targets[0][0] >= 12.0:
                    if _assign_order(uid, bomb_targets[0][1], "air_bomb"):
                        continue

            # Sub-tree 4c: Support highest-leverage ground battle within 2 steps.
            best_bt = None
            best_bt_score = -1e9
            for tid in battle_candidates:
                if tid not in reachable:
                    continue
                # Avoid flying 1-2 lone fighters into overwhelming enemy air/AA without ground support.
                friendly_ground = my_army_on[tid] + committed_to[tid]
                if friendly_ground == 0 and enemy_air_on[tid] >= u.strength.get("ftr", 0) + 2:
                    continue
                sc = (
                    _tile_value(work_state, tid, cid)
                    + (12.0 if tid in main_battle_tiles else 0.0)
                    + min(friendly_ground, 8) * 1.5
                    + min(enemy_army_on[tid], 8) * 1.2
                    - (6.0 if enemy_air_on[tid] > u.strength.get("ftr", 0) * 2 else 0.0)
                )
                if sc > best_bt_score:
                    best_bt_score = sc
                    best_bt = tid
            if best_bt and best_bt != u.tile_id:
                _assign_order(uid, best_bt, "air_cas")

        # Node 4: Oil Bidding Decision Tree (opponent-aware & production-preserving)
        oil_bid = self._choose_oil_bid(state, cid, ctx, max_bid, emergency_turn, main_battle_tiles, committed_to)

        plan: dict = {
            "oil_bid": oil_bid,
            "orders": orders,
            "plan_note": f"DT[{self.profile.name}] bid={oil_bid} ord={len(orders)}",
        }
        if reorg:
            plan["reorg"] = reorg

        # Node 5: Atomic final verification against Decision.submit on a copy; prune safely if any edge conflict.
        try:
            Decision(state, cid).submit(GameEngine(state), plan)
            return plan
        except ValueError:
            # Drop orders one-by-one from the tail or fall back without reorg if sandbox detects conflict.
            safe_orders = list(orders)
            while safe_orders:
                candidate = {"oil_bid": oil_bid, "orders": safe_orders, "plan_note": plan["plan_note"]}
                if reorg:
                    candidate["reorg"] = reorg
                try:
                    Decision(state, cid).submit(GameEngine(state), candidate)
                    return candidate
                except ValueError:
                    safe_orders.pop()
            return {"oil_bid": min(oil_bid, max_bid), "orders": [], "plan_note": "DT fallback hold"}

    def _choose_oil_bid(
        self,
        state,
        cid: str,
        ctx: dict,
        max_bid: int,
        emergency_turn: bool,
        main_battle_tiles: list[str],
        committed_to: Counter[str],
    ) -> int:
        if max_bid <= 0:
            return 0
        nation = ctx["nations"][cid]
        stock = nation["stockpile"]
        exp_inc = nation["expected_income"]
        # Reserve enough oil to build armor with available iron (2 iron + 1 oil per arm).
        oil_needed_for_arm = min(stock["iron"] // 2, 4)
        surplus_oil = max(0, stock["oil"] - oil_needed_for_arm)

        # Read opponent's recent bids from memory if available.
        mem_bids = (ctx.get("memory") or {}).get("bids") or []
        enemy_recent_bids: list[int] = []
        for entry in mem_bids[-3:]:
            if not isinstance(entry, dict):
                continue
            for k, v in entry.items():
                if k not in ("r", cid) and isinstance(v, int):
                    enemy_recent_bids.append(v)

        major_offensive = sum(committed_to[t] for t in main_battle_tiles) >= 6
        if emergency_turn or major_offensive:
            cap = max(1, int(round(max_bid * self.profile.bid_aggression)))
            if enemy_recent_bids:
                # Outbid opponent's recent max by +1, never massively overbidding vs 0-bid players.
                target = min(max(enemy_recent_bids) + 1, cap, max_bid)
            else:
                target = min(2 if emergency_turn else 1, cap, max_bid)
            if not emergency_turn and stock["oil"] <= 2 and exp_inc["oil"] <= 4:
                return min(1, max_bid)
            return max(0, min(target, max_bid))

        if main_battle_tiles:
            if enemy_recent_bids and max(enemy_recent_bids) == 0:
                return min(1, max_bid)
            return min(surplus_oil, 1, max_bid)

        return 0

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
                    and tile.bomb_tokens < 3
                    and (tile.is_capital or tile.can_produce_units or tile.base_production.oil + tile.base_production.iron >= 2)
                )
                urgent_ground = enemy_surface_units >= 4 and my_units > 0 and my_units <= enemy_units + 2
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
