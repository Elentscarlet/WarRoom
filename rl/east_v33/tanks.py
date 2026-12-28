"""German low-bid armor opponent for Eastern Front training and evaluation."""

from collections import Counter, defaultdict
from dataclasses import asdict
from itertools import combinations

from rl.east_v3 import env as e
from rl.east_v3.front import _front_value, _power, build_value

from .player import Player
from .search import plan


def _forces(state, country):
    forces = defaultdict(Counter)
    for (cid, _), u in state.units.items():
        if cid == country and u.unit_type == e.UnitType.ARMY and not state.tiles[u.tile_id].is_sea:
            forces[u.tile_id].update(u.strength)
    return forces


def _capacity(stock, troop):
    return min(stock[k] // cost for k, cost in asdict(e.UNIT_PRODUCTION_COSTS[troop]).items() if cost)


def production(d):
    ctx = d.payload()
    sites = ctx["sites"]
    stock = Counter(ctx["nations"]["GER"]["stockpile"])
    own = _forces(d._state, "GER")
    total = sum(own.values(), Counter())
    for batch in d._state.pending_deployments.get("GER", {}).values():
        total.update(batch)
    distance = e._bfs_land_dist([t for t in d._state.countries["SOV"].tile_ids if t in e.LAND_GRAPH])
    factories = sorted(sites, key=lambda t: (distance.get(t, 99) > 2, -sites[t], distance.get(t, 99), t))
    allocations = defaultdict(Counter)

    def buy(troop, limit):
        for tid in factories:
            free = sites[tid] - sum(allocations[tid].values())
            n = min(free, _capacity(stock, troop), limit)
            if n:
                allocations[tid][troop] += n
                stock.subtract({k: n * v for k, v in asdict(e.UNIT_PRODUCTION_COSTS[troop]).items()})
                limit -= n

    # Replace the last missing artillery once the army already has a tank force.
    need_gun = total["arm"] >= 3 and not total["art"]
    if need_gun:
        buy("art", 1)
    if ctx["can_spend_oil"]:
        buy("arm", sum(sites.values()))
    if not need_gun:
        buy("art", 1)
    buy("inf", sum(sites.values()))
    return dict(allocations={t: dict(g) for t, g in allocations.items() if g},
                relief_payment={}, reserve_reason="优先生产坦克，剩余资源留待下轮。")


def tanks_needed(enemy):
    """Scale the tank reserve with visible ground fire, up to the battle dice limit."""
    return max(3, _power(Counter(enemy)) // 4 + 1)


def _ground_moves(state):
    """Only credit forces that can reach the battlefield intact."""
    options = {}
    for (cid, uid), unit in state.units.items():
        if cid != "GER" or unit.unit_type != e.UnitType.ARMY or state.tiles[unit.tile_id].is_sea:
            continue
        options[uid] = {dst: mode for dst, mode, _, n in e.legal_destinations_for_unit(state, cid, uid)
                        if dst in e.LAND_GRAPH and n == sum(unit.strength.values())}
    return options


def joint_attack(state, own, enemy, moves, budget):
    """Choose one coordinated thrust. Composition is measured only at the battle site."""
    by_target = defaultdict(list)
    targets = set(state.countries["SOV"].tile_ids) | set(enemy)
    for uid, options in moves.items():
        for dst in sorted(targets.intersection(options)):
            by_target[dst].append(uid)
    best, orders = 0.0, {}
    for dst, ids in by_target.items():
        defenders = enemy.get(dst, Counter())
        present = own.get(dst, Counter())
        # Orders from the same contested origin share a single pinning budget.
        for size in range(1, min(len(ids), budget) + 1):
            for group in combinations(ids, size):
                force, leaving = present.copy(), Counter()
                for uid in group:
                    u = state.units["GER", uid]
                    force.update(u.strength)
                    leaving[u.tile_id] += sum(u.strength.values())
                if any(n > sum(own[t].values()) - sum(enemy.get(t, {}).values()) for t, n in leaving.items()):
                    continue
                if force["arm"] < tanks_needed(defenders):
                    continue
                # Reward extra colors and a tank-heavy mix without requiring either.
                value = _front_value(force, defenders) - _front_value(present, defenders)
                value += 0.5 * (force["inf"] == 1) + 0.5 * (force["art"] == 1)
                value += 0.25 * build_value(state.pending_deployments.get("SOV", {}).get(dst, {}))
                value += 6 * state.tiles[dst].is_capital + 0.5 * state.tiles[dst].victory_points
                value -= 0.20 * size + 0.08 * _power(defenders)
                if value > best:
                    best, orders = value, dict.fromkeys(group, dst)
    return orders


def _capital_orders(state, base, moves, own, enemy, danger, budget):
    """Reserve capital moves before looking for a tank concentration."""
    home, goal = e.CAP["GER"], e.CAP["SOV"]
    orders = {}
    if danger or home not in state.countries["GER"].tile_ids:
        orders.update((uid, dst) for uid, dst in base.items() if dst == home)
    # A single army can take an undefended capital. Protect the search's existing
    # strike, or send an available unit even if it falls below the tank threshold.
    strike = {uid: dst for uid, dst in base.items() if dst == goal}
    if (len(orders) < budget and goal in state.countries["SOV"].tile_ids
            and not enemy.get(goal) and not own.get(goal)
            and not any(state.units["GER", i].unit_type == e.UnitType.ARMY for i in strike)):
        available = [uid for uid, options in moves.items() if uid not in orders and goal in options]
        if available:
            uid = max(available, key=lambda i: sum(state.units["GER", i].strength.values()))
            orders[uid] = goal
    orders.update(strike)
    return dict(list(orders.items())[:budget])


def _stage(state, own, moves, orders, target):
    """Approach the front from the rear, preferring short routes when bidding low."""
    soviet = set(state.countries["SOV"].tile_ids)
    front = {t for t in state.countries["GER"].tile_ids if t in e.LAND_GRAPH
             and not state.tiles[t].in_conflict and soviet.intersection(e.LAND_GRAPH[t])}
    for uid, options in moves.items():
        u = state.units["GER", uid]
        if uid in orders or u.tile_id == target or u.tile_id in front or state.tiles[u.tile_id].in_conflict:
            continue
        choices = front.intersection(options)
        if not choices:
            continue
        dst = min(choices, key=lambda t: (
            options[t] == "rail", -own[t]["arm"], e.DIST_TO_CAP[e.CAP["SOV"]].get(t, 99), t,
        ))
        orders[uid] = dst


class TankPlayer(Player):
    country = "GER"
    plans = None  # Adaptive policy from round one, no scripted orders.

    def planning(self, d):
        state = d._state
        ctx = d.payload()
        raw, _, _ = plan(state, "GER", self.models, self.rng, self.k, self.last_bid)
        base = {o["unit_id"]: o["to_tile_id"] for o in raw["orders"]}
        budget = ctx["max_orders"]
        danger = e.capital_pressure(state, "GER")
        own, enemy = _forces(state, "GER"), _forces(state, "SOV")
        moves = _ground_moves(state)
        home, goal = e.CAP["GER"], e.CAP["SOV"]
        # Keep the home garrison under threat, and hold any foothold in Moscow.
        holding = {goal}
        if danger:
            holding.add(home)
        moves = {uid: opts for uid, opts in moves.items() if state.units["GER", uid].tile_id not in holding}
        orders = _capital_orders(state, base, moves, own, enemy, danger, budget)
        for uid, dst in orders.items():
            unit = state.units["GER", uid]
            if unit.unit_type == e.UnitType.ARMY:
                # A force committed to a capital cannot contribute at its old site.
                own[unit.tile_id] -= Counter(unit.strength)
                if dst in moves.get(uid, {}):
                    own[dst].update(unit.strength)
            moves.pop(uid, None)

        attack = joint_attack(state, own, enemy, moves, budget - len(orders))
        target = next(iter(attack.values()), None)
        orders.update(attack)
        # The threshold selects the main thrust only. Retain independent raids,
        # pinning moves and occupations, even for one-tank formations.
        for uid, dst in base.items():
            unit = state.units["GER", uid]
            if unit.unit_type == e.UnitType.ARMY and (unit.tile_id in holding or unit.tile_id == target):
                continue
            orders.setdefault(uid, dst)
        if not danger and len(orders) < budget:
            _stage(state, own, moves, orders, target)

        stock = Counter(asdict(state.countries["GER"].stockpile))
        spare = stock["oil"] - _capacity(stock, "arm")
        bid = min(ctx["max_bid"], int(spare > 0 and raw["oil_bid"] > 0))
        return dict(oil_bid=bid, reorg=[],
                    orders=[dict(unit_id=i, to_tile_id=t) for i, t in list(orders.items())[:budget]])

    def policy(self, engine, d):
        if d._cid != self.country:
            raise ValueError("Tank opponent requires Germany")
        if d._battle:
            return super().policy(engine, d)
        answer = self.planning(d) if d._planning else production(d)
        return answer, d.submit(engine, answer)
