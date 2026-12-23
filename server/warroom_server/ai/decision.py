"""Shared choices for offline play and future model requests. No network I/O."""

import json
from collections import Counter
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path

from ..game.combat_session import LAND_SLOTS, OCEAN_SLOTS, MAX_DICE_PER_STAGE
from ..game.morale import CASUALTY_POINTS
from ..game.movement import _required_pinned_troops, find_movement_route
from ..game.phases import Phase
from ..game.production import RELIEF_TOTAL_COST, UNIT_PRODUCTION_COSTS, validate_production_order
from ..game.refit import naval_deploy_sea_tiles
from .context import static_map, summarize


@lru_cache(maxsize=8)
def _instructions(phase, map_json, costs_json):
    root = Path(__file__).with_name("rules")
    def read(name):
        return (root / (name + ".md")).read_text(encoding="utf-8").strip()

    stats = [
        "## 战斗参数",
        f"每方空战和地面或海面交战各最多 {MAX_DICE_PER_STAGE} 骰。同一战场同一兵种的第一行是默认姿态。",
    ]
    for label, slots in (("### 陆地战场", LAND_SLOTS), ("### 海域战场", OCEAN_SLOTS)):
        stats.append("")
        stats.append(label)
        stats.append("| 兵种 | 姿态 | 对空骰 | 轰炸/对地海 | 耐久 |")
        stats.append("|---|---|---:|---|---:|")
        for slot in slots:
            stats.append(f"| {slot['troop']} | {slot['stance']} | {slot['air']} | "
                         f"{slot['surface_label']}{slot['surface']} | {slot['hp']} |")
    stats.append("")
    stats.append("每枚损失的伤亡分：" + json.dumps(CASUALTY_POINTS, separators=(",", ":")))
    static_block = "\n\n".join((
        "## 静态地图 (map)\n" + map_json,
        "## 单位造价 (unit_costs)\n" + costs_json,
    ))
    return "\n\n".join((read("core"), read("eastern_front"), read("battle"),
                        "\n".join(stats), static_block, read(phase.name.lower())))


def _planning(state, cid, context):
    country = context["nations"][cid]
    context["max_orders"] = min(9, country["max_planning_orders"])
    context["max_bid"] = country["stockpile"]["oil"] if state.countries[cid].can_gain_oil else 0


def _offline_attacks(state, cid, context):
    board = context["board"]
    groups = {}
    for (owner, uid), unit in state.units.items():
        src = unit.tile_id
        tile = state.tiles[src]
        if owner != cid or unit.unit_type.value != "army" or tile.is_sea or tile.is_capital:
            continue
        for dest in sorted(n for n in tile.neighbor_ids if n in board):
            if board[dest]["owner"] not in (None, cid):
                moving = sum(unit.strength.values()) - _required_pinned_troops(
                    unit, cid, tile, state.units,
                    pact_active=state.pact_active, next_tile=state.tiles[dest], countries=state.countries,
                )
                if moving > 0:
                    groups.setdefault(dest, []).append((uid, src, moving))
    for dest, moves in groups.items():
        total = 0
        origins = set()
        orders = []
        for uid, src, moving in sorted(moves, key=lambda x: -x[2]):
            if len(orders) >= context["max_orders"]:
                break
            if src in origins and board[src].get("conflict"):
                continue
            origins.add(src)
            total += moving
            orders.append({"unit_id": uid, "to_tile_id": dest})
        if orders:
            yield dest, orders, total


def _production(state, view, cid, context):
    country = state.countries[cid]
    pending = view["pending_deployments"].get(cid, {})
    sites = {}
    for tid in country.tile_ids:
        free = view["tile_production_limits"].get(tid, 0) - sum(pending.get(tid, {}).values())
        if free > 0 and tid not in view["conflict_tiles"]:
            sites[tid] = free
    context["sites"] = sites

    context["naval_sites"] = {tid: seas for tid in sites
                              if (seas := naval_deploy_sea_tiles(tid, state.tiles))}
    context["relief_cost"] = RELIEF_TOTAL_COST
    context["max_relief"] = country.stress
    context["can_spend_oil"] = country.can_gain_oil


def _offline_production(state, context, unit_costs, cid):
    nation = context["nations"][cid]
    stock = dict(nation["stockpile"])
    sites = context["sites"]
    reserve = min(stock["oil"], 1) if context["can_spend_oil"] else stock["oil"]
    stock["oil"] -= reserve
    payment = {}
    if (nation["stress"] and nation["stress"] >= nation["pressure_limit"] - 1
            and sum(stock.values()) >= RELIEF_TOTAL_COST):
        need = RELIEF_TOTAL_COST
        for key in ("osr", "iron", "oil"):
            amount = min(stock[key], need)
            if amount:
                payment[key] = amount
                stock[key] -= amount
                need -= amount
    allocations = {}
    # Spend odd steel on armor before pairing the rest for artillery.
    def nearby_armies(tid):
        board = context["board"]
        return sum(branches.get("army", 0)
                   for nb in state.tiles[tid].neighbor_ids if nb in board and not state.tiles[nb].is_sea
                   for owner, branches in board[nb].get("stationed", {}).items() if owner != cid)

    for tid in sorted(sites, key=nearby_armies):
        for _ in range(sites[tid]):
            order = ("arm", "art", "inf") if stock["iron"] % 2 else ("art", "arm", "inf")
            for troop in order:
                price = unit_costs.get(troop)
                if price and all(stock[k] >= v for k, v in price.items()):
                    items = allocations.setdefault(tid, {})
                    items[troop] = items.get(troop, 0) + 1
                    for key, amount in price.items():
                        stock[key] -= amount
                    break
            else:
                break
    reason = "剩余资源受陆军成本或产能限制。"
    if reserve and context["can_spend_oil"]:
        reason = "保留石油用于竞价。" + (reason if any(stock.values()) else "")
    return {"allocations": allocations, "relief_payment": payment,
            "reserve_reason": reason if sum(stock.values()) + reserve else ""}


def _production_order(state, cid, context, unit_costs, answer):
    if not isinstance(answer, dict) or set(answer) != {"allocations", "relief_payment", "reserve_reason"}:
        raise ValueError("Invalid production response")
    allocations, payment, reason = answer["allocations"], answer["relief_payment"], answer["reserve_reason"]
    if not isinstance(allocations, dict) or not isinstance(payment, dict) or not isinstance(reason, str):
        raise ValueError("Invalid production fields")
    if (not set(payment) <= {"oil", "iron", "osr"}
            or any(type(n) is not int or n < 0 for n in payment.values())):
        raise ValueError("Invalid relief payment")
    relief_count, remainder = divmod(sum(payment.values()), RELIEF_TOTAL_COST)
    if remainder or relief_count > context["max_relief"]:
        raise ValueError("Invalid relief count")
    units = Counter()
    for tid, items in allocations.items():
        if tid not in context["sites"] or not isinstance(items, dict) or not items:
            raise ValueError("Invalid production site")
        for troop, count in items.items():
            if troop not in unit_costs or type(count) is not int or count <= 0:
                raise ValueError("Invalid troop or count")
            if troop in ("SS", "CR", "CV", "BB") and tid not in context["naval_sites"]:
                raise ValueError("Naval production needs an active sea region")
            units[troop] += count
        if sum(items.values()) > context["sites"][tid]:
            raise ValueError("Insufficient factory capacity")
    country = state.countries[cid]
    total, cleaned = validate_production_order(country, units, relief_count, payment)
    cost = asdict(total)
    remaining = {k: v - cost[k] for k, v in asdict(country.stockpile).items()}
    if any(remaining.values()) and not reason.strip():
        raise ValueError("Missing reason for reserves")
    return dict(units=cleaned, allocations=allocations, relief_payment=payment,
                relief_count=relief_count, cost=cost, remaining=remaining, reserve_reason=reason.strip())


def _battle(session, state, cid):
    forces = {country: Counter() for country in session["participants"]}
    for token in session["tokens"]:
        forces[token["country_id"]][token["troop"]] += 1
    slots = OCEAN_SLOTS if session["is_sea"] else LAND_SLOTS
    allowed = {troop: [s["stance"] for s in slots if s["troop"] == troop]
               for troop in forces[cid]}
    tid = session["tile_id"]
    tile = state.tiles[tid]
    owner = next((k for k, c in state.countries.items() if tid in c.tile_ids), None)
    info = {
        "tile_id": tid,
        "is_sea": session["is_sea"],
        "owner": owner,
        "forces": {k: dict(v) for k, v in forces.items()},
        "allowed": allowed,
    }
    if tile.is_capital:
        info["capital"] = True
    if tile.victory_points:
        info["vp"] = tile.victory_points
    if tile.can_produce_units:
        info["factory_limit"] = tile.production_unit_limit
    if tile.bomb_tokens:
        info["bombs"] = tile.bomb_tokens
    return info


def _submit_battle(engine, cid, battle, answer):
    tid = battle["tile_id"]
    allowed = battle["allowed"]
    if not isinstance(answer, dict) or set(answer) != {"stances"}:
        raise ValueError("Expected stance allocations")
    choices = answer["stances"]
    if not isinstance(choices, dict) or choices.keys() != allowed.keys():
        raise ValueError("Expected all participating troop types")
    session = engine.state.combat_sessions[tid]
    current = Counter((t["troop"], t["stance"]) for t in session["tokens"] if t["country_id"] == cid)
    updates = []
    for troop, options in allowed.items():
        allocation = choices[troop]
        if (not isinstance(allocation, dict) or not set(allocation) <= set(options)
                or any(type(n) is not int or n < 0 for n in allocation.values())
                or sum(allocation.values()) != battle["forces"][cid][troop]):
            raise ValueError("Invalid stance or troop count")
        delta = {s: allocation.get(s, 0) - current[troop, s] for s in options}
        for source in options:
            for target in options:
                count = min(-delta[source], delta[target])
                if count > 0:
                    updates.append(dict(troop=troop, from_stance=source, to_stance=target, count=count))
                    delta[source] += count
                    delta[target] -= count
    if updates:
        engine.combat_set_stance(cid, tid, updates)
    engine.combat_confirm(cid, tid, True)
    engine.combat_auto_roll(tid)
    return {"tile_id": tid, "stances": choices}


class Decision:
    def __init__(self, state, cid, tile_id=None):
        phase = state.round_state.phase
        if state.scenario_id != "eastern_front" or state.game_winner:
            raise ValueError("No active Eastern Front decision")
        self._battle = None
        if phase == Phase.COMBAT:
            session = state.combat_sessions.get(tile_id)
            if (not session or session["stage"] != "setup" or cid not in session["participants"]
                    or cid in session["confirmed_countries"]):
                raise ValueError("No pending stance decision")
            self._battle = _battle(session, state, cid)
            planning = False
        elif phase == Phase.PLANNING and cid not in state.planning_bids and not state.turn_order_picker_queue:
            planning = True
        elif phase == Phase.PRODUCTION and not state.production_assigning and cid not in state.phase_confirmations:
            planning = False
        else:
            raise ValueError("No pending AI decision")
        self._state = state
        self._cid = cid
        view = state.to_snapshot(viewer_player_id=state.countries[cid].player_id)
        view["previous_operations"] = state.previous_operations.get(cid, [])
        self._static_map = static_map(state)
        self._unit_costs = {
            troop: asdict(price) for troop, price in UNIT_PRODUCTION_COSTS.items()
            if state.countries[cid].can_gain_oil or troop in ("inf", "art")
        }
        self._context = summarize(view, state, cid)
        self._planning = planning
        if self._battle:
            self._context.update(battle=self._battle, task="为本国在当前战场的全部参战棋子分配姿态。")
            return
        if planning:
            _planning(state, cid, self._context)
        else:
            _production(state, view, cid, self._context)
            self._context["current_operations"] = [
                {k: move[k] for k in ("unit_id", "from_tile_id", "to_tile_id", "status") if k in move}
                for move in view["movement_log"] if move.get("country_id") == cid
            ]

        self._context["task"] = (
            "按战略规划规则返回本国竞价和命令。"
            if planning else "按生产规则返回本国生产订单。"
        )

    def payload(self):
        return self._context

    def messages(self):
        payload = self.payload()
        map_json = json.dumps(self._static_map, ensure_ascii=False, separators=(",", ":"))
        costs_json = json.dumps(self._unit_costs, ensure_ascii=False, separators=(",", ":"))
        return [{"role": "system", "content": _instructions(self._state.round_state.phase, map_json, costs_json)},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))}]

    def offline(self):
        if self._battle:
            counts = self._battle["forces"][self._cid]
            return {"stances": {t: {options[0]: counts[t]} for t, options in self._battle["allowed"].items()}}
        if not self._planning:
            return _offline_production(self._state, self._context, self._unit_costs, self._cid)
        best, selected = -1, []
        for dest, orders, moving in _offline_attacks(self._state, self._cid, self._context):
            defense = sum(sum(u.strength.values()) for (owner, _), u in self._state.units.items()
                          if owner != self._cid and u.tile_id == dest)
            score = moving - defense + self._state.tiles[dest].victory_points
            if score > best:
                selected, best = orders, score
        return {"orders": selected, "oil_bid": min(int(best >= 0), self._context["max_bid"])}

    def _submit_plan(self, engine, answer):
        if not isinstance(answer, dict) or set(answer) != {"orders", "oil_bid"}:
            raise ValueError("Invalid plan")
        bid, moves = answer["oil_bid"], answer["orders"]
        if type(bid) is not int or not 0 <= bid <= self._context["max_bid"]:
            raise ValueError("Invalid oil bid")
        if not isinstance(moves, list) or len(moves) > self._context["max_orders"]:
            raise ValueError("Invalid number of orders")
        orders = []
        seen = set()
        for move in moves:
            if not isinstance(move, dict) or set(move) != {"unit_id", "to_tile_id"}:
                raise ValueError("Invalid movement order")
            uid, dest = move["unit_id"], move["to_tile_id"]
            if not isinstance(uid, str) or not isinstance(dest, str) or uid in seen:
                raise ValueError("Invalid or duplicate command")
            state = self._state
            unit = state.units.get((self._cid, uid))
            if unit is None:
                raise ValueError("Unknown unit")
            path, _ = find_movement_route(
                self._cid, unit, dest, state.countries, state.tiles, state.units, state.railways,
                pact_active=state.pact_active, scenario_id=state.scenario_id,
            )
            if not path or _required_pinned_troops(
                unit, self._cid, state.tiles[unit.tile_id], state.units, pact_active=state.pact_active,
                next_tile=state.tiles[path[1]], countries=state.countries,
            ) >= sum(unit.strength.values()):
                raise ValueError("Illegal route or fully pinned unit")
            seen.add(uid)
            orders.append(dict(move, from_tile_id=unit.tile_id))
        engine.submit_planning(self._cid, bid, orders)
        return {"orders": orders, "oil_bid": bid}

    def submit(self, engine, answer):
        if self._battle:
            tid = self._battle["tile_id"]
            if (engine.state.match_id != self._state.match_id
                    or engine.state.round_state != self._state.round_state
                    or engine.state.combat_sessions.get(tid) != self._state.combat_sessions.get(tid)):
                raise ValueError("Stale decision")
            return _submit_battle(engine, self._cid, self._battle, answer)
        if engine.state is not self._state:
            raise ValueError("Stale decision")
        if self._planning:
            return self._submit_plan(engine, answer)
        choice = _production_order(self._state, self._cid, self._context, self._unit_costs, answer)
        engine.submit_production(
            self._state.round_state.officers.scheduler, self._cid, choice["units"],
            choice["relief_count"], choice["relief_payment"], allocations=choice["allocations"],
        )
        return choice
