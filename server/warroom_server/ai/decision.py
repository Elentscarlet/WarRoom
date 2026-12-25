"""Shared choices for offline play and future model requests. No network I/O."""

import json
from collections import Counter
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path

from ..game.combat_session import LAND_SLOTS, OCEAN_SLOTS, MAX_DICE_PER_STAGE, _has_port_support, _side_of, open_combat_session
from ..game.engine import GameEngine
from ..game.models import CountryStatus
from ..game.morale import CASUALTY_POINTS
from ..game.movement import AXIS_COUNTRIES, _required_pinned_troops, find_movement_route
from ..game.phases import Phase
from ..game.production import RELIEF_TOTAL_COST, UNIT_PRODUCTION_COSTS, validate_production_order
from ..game.refit import naval_deploy_sea_tiles
from .context import format_static_map, static_map, summarize


@lru_cache(maxsize=8)
def _instructions(phase, map_text, costs_json):
    root = Path(__file__).with_name("rules")
    def read(name):
        return (root / (name + ".md")).read_text(encoding="utf-8").strip()

    stats = [
        "## 战斗参数",
        f"每方空战和地/海交战各最多 {MAX_DICE_PER_STAGE} 骰；同一战场同一兵种首行为默认姿态。",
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
    stats.append("每枚伤亡分：" + json.dumps(CASUALTY_POINTS, separators=(",", ":")))
    static_block = "\n\n".join((
        "## 静态地图 (map)\n" + map_text,
        "## 单位造价 (unit_costs)\n" + costs_json,
    ))
    return "\n\n".join((read("core"), read("eastern_front"), read("battle"),
                        "\n".join(stats), static_block, read(phase.name.lower())))


_COUNTRY_LABELS_ZH = {"GER": "德国", "SOV": "苏联", "ITA": "意大利", "JPN": "日本", "UK": "英国", "USA": "美国", "CHN": "中国"}


def _ai_strength_summary(state, cid):
    ai_total = 0
    ai_army = 0
    enemy_total = 0
    for (owner, _), unit in state.units.items():
        cnt = sum(unit.strength.values())
        if cnt <= 0:
            continue
        if owner == cid:
            ai_total += cnt
            if unit.unit_type.value == "army":
                ai_army += cnt
        else:
            enemy_total += cnt
    home_capital = "G1" if cid == "GER" else ("R1" if cid == "SOV" else None)
    capital_lost = bool(home_capital and home_capital not in state.countries[cid].tile_ids)
    return ai_total, ai_army, enemy_total, capital_lost


def _ai_can_surrender(state, cid) -> bool:
    if state.round_state.round_number < 3:
        return False
    ai_total, _ai_army, enemy_total, capital_lost = _ai_strength_summary(state, cid)
    if capital_lost:
        return True
    if ai_total <= 4 or (enemy_total > 0 and ai_total * 2 <= enemy_total):
        return True
    status = state.countries[cid].status
    if status in (CountryStatus.ECONOMIC_COLLAPSE, CountryStatus.MASS_DESERTIONS) and ai_total < enemy_total:
        return True
    return False


def _planning(state, cid, context):
    country = context["nations"][cid]
    context["max_orders"] = min(9, country["max_planning_orders"])
    context["max_bid"] = country["stockpile"]["oil"] if state.countries[cid].can_gain_oil else 0
    if _ai_can_surrender(state, cid):
        context["can_surrender"] = True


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
            raise ValueError(f"Invalid production site {tid!r}")
        for troop, count in items.items():
            if troop not in unit_costs or type(count) is not int or count <= 0:
                raise ValueError(f"Invalid troop {troop!r} or count {count!r} at {tid!r}")
            if troop in ("SS", "CR", "CV", "BB") and tid not in context["naval_sites"]:
                raise ValueError(f"Naval production {troop!r} not allowed at {tid!r}")
            units[troop] += count
        if sum(items.values()) > context["sites"][tid]:
            raise ValueError(f"Factory {tid!r} capacity {context['sites'][tid]} exceeded")
    country = state.countries[cid]
    total, cleaned = validate_production_order(country, units, relief_count, payment)
    cost = asdict(total)
    remaining = {k: v - cost[k] for k, v in asdict(country.stockpile).items()}
    if any(remaining.values()) and not reason.strip():
        raise ValueError("Missing reason for reserves")
    return dict(units=cleaned, allocations=allocations, relief_payment=payment,
                relief_count=relief_count, cost=cost, remaining=remaining, reserve_reason=reason.strip())


def _max_dice_by_troop(slots):
    max_surface = {}
    max_air = {}
    for slot in slots:
        tr = slot["troop"]
        if slot.get("surface_label") != "轰炸":
            max_surface[tr] = max(max_surface.get(tr, 0), int(slot["surface"]))
        max_air[tr] = max(max_air.get(tr, 0), int(slot["air"]))
    return max_surface, max_air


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
    my_side = _side_of(cid)
    max_surface, max_air = _max_dice_by_troop(slots)
    my_units = sum(forces[cid].values())
    my_types = sum(1 for v in forces[cid].values() if v > 0)
    enemy_forces = Counter()
    for p, cnts in forces.items():
        if _side_of(p) != my_side:
            enemy_forces.update(cnts)
    enemy_units = sum(enemy_forces.values())
    enemy_types = sum(1 for v in enemy_forces.values() if v > 0)
    enemy_air_units = enemy_forces.get("ftr", 0) + enemy_forces.get("bmr", 0)
    enemy_max_surface = min(30, sum(max_surface.get(t, 0) * n for t, n in enemy_forces.items()))
    enemy_max_air = min(30, sum(max_air.get(t, 0) * n for t, n in enemy_forces.items()))
    info = {
        "tile_id": tid,
        "is_sea": session["is_sea"],
        "owner": owner,
        "forces": {k: dict(v) for k, v in forces.items()},
        "allowed": allowed,
        "summary": {
            "my_units": my_units,
            "enemy_units": enemy_units,
            "my_types": my_types,
            "enemy_types": enemy_types,
            "enemy_air_units": enemy_air_units,
            "enemy_max_surface_dice": enemy_max_surface,
            "enemy_max_air_dice": enemy_max_air,
        },
    }
    if tile.is_capital:
        info["capital"] = True
    if tile.victory_points:
        info["vp"] = tile.victory_points
    if tile.can_produce_units:
        info["factory_limit"] = tile.production_unit_limit
    if tile.bomb_tokens:
        info["bombs"] = tile.bomb_tokens
    if session["is_sea"]:
        info["port_support"] = {
            p: _has_port_support(tid, _side_of(p), state.countries, state.tiles)
            for p in session["participants"]
        }
    return info


def _offline_battle(battle, cid):
    counts = battle["forces"][cid]
    allowed = battle["allowed"]
    my_side = _side_of(cid)
    enemy_air = sum(
        cnts.get("ftr", 0) + cnts.get("bmr", 0)
        for p, cnts in battle["forces"].items()
        if _side_of(p) != my_side
    )
    summary = battle.get("summary", {})
    my_units = int(summary.get("my_units", sum(counts.values())))
    enemy_units = int(summary.get("enemy_units", 0))
    enemy_surface_dice = int(summary.get("enemy_max_surface_dice", 0))
    is_sea = bool(battle.get("is_sea", False))
    stances = {}
    for troop, options in allowed.items():
        n = counts[troop]
        if troop == "ftr":
            surface_stance = "对海" if is_sea else "对地"
            if enemy_air <= 0 and surface_stance in options:
                stances[troop] = {surface_stance: n}
            elif "制空" in options and surface_stance in options:
                cap = min(n, max(1, enemy_air))
                alloc = {"制空": cap}
                if n > cap:
                    alloc[surface_stance] = n - cap
                stances[troop] = alloc
            else:
                stances[troop] = {options[0]: n}
        elif troop == "bmr":
            if not is_sea and "空地支援" in options:
                stances[troop] = {"空地支援": n}
            else:
                stances[troop] = {options[0]: n}
        elif troop == "art":
            if enemy_air >= 2 and "防空" in options:
                stances[troop] = {"防空": n}
            elif "对地" in options:
                stances[troop] = {"对地": n}
            else:
                stances[troop] = {options[0]: n}
        elif troop == "inf":
            if (enemy_surface_dice >= 8 or my_units <= enemy_units) and "防御" in options:
                stances[troop] = {"防御": n}
            elif "进攻" in options:
                stances[troop] = {"进攻": n}
            else:
                stances[troop] = {options[0]: n}
        elif troop == "arm":
            if enemy_surface_dice >= 10 and my_units <= enemy_units and "防御" in options:
                stances[troop] = {"防御": n}
            elif "进攻" in options:
                stances[troop] = {"进攻": n}
            else:
                stances[troop] = {options[0]: n}
        else:
            stances[troop] = {options[0]: n}
    return {"stances": stances}


def _validate_battle_answer(cid, battle, answer):
    allowed = battle["allowed"]
    if not isinstance(answer, dict) or set(answer) != {"stances"}:
        raise ValueError("Expected stance allocations")
    choices = answer["stances"]
    if not isinstance(choices, dict) or choices.keys() != allowed.keys():
        raise ValueError("Expected all participating troop types")
    normalized = {}
    for troop, options in allowed.items():
        allocation = choices[troop]
        if (not isinstance(allocation, dict) or not set(allocation) <= set(options)
                or any(type(n) is not int or n < 0 for n in allocation.values())
                or sum(allocation.values()) != battle["forces"][cid][troop]):
            raise ValueError("Invalid stance or troop count")
        normalized[troop] = dict(allocation)

    # Deterministic safeguard: when enemy has 0 air units, CAP fighters (0 surface dice)
    # and AA artillery (1 vs 2 surface dice) are strictly dominated and always misallocations.
    enemy_air = int(battle.get("summary", {}).get("enemy_air_units", 0))
    if enemy_air == 0:
        is_sea = bool(battle.get("is_sea", False))
        if "ftr" in normalized and normalized["ftr"].get("制空", 0) > 0:
            surf = "对海" if is_sea else "对地"
            if surf in allowed.get("ftr", ()):
                moved = normalized["ftr"].pop("制空")
                normalized["ftr"][surf] = normalized["ftr"].get(surf, 0) + moved
        if "art" in normalized and normalized["art"].get("防空", 0) > 0:
            if "对地" in allowed.get("art", ()):
                moved = normalized["art"].pop("防空")
                normalized["art"]["对地"] = normalized["art"].get("对地", 0) + moved
    return normalized


def _submit_battle(engine, cid, battle, answer):
    tid = battle["tile_id"]
    allowed = battle["allowed"]
    choices = _validate_battle_answer(cid, battle, answer)
    session = engine.state.combat_sessions[tid]
    current = Counter((t["troop"], t["stance"]) for t in session["tokens"] if t["country_id"] == cid)
    updates = []
    for troop, options in allowed.items():
        allocation = choices[troop]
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
    def __init__(self, state, cid, tile_id=None, *, memory=None, experience=None, opponent_tendencies=None):
        phase = state.round_state.phase
        if state.scenario_id != "eastern_front" or state.game_winner:
            raise ValueError("No active Eastern Front decision")
        self._battle = None
        if phase == Phase.COMBAT:
            session = state.combat_sessions.get(tile_id)
            if session is None:
                tile = state.tiles.get(tile_id)
                if tile is None or not tile.in_conflict or tile.conflict_flipped:
                    raise ValueError("No pending stance decision")
                session = open_combat_session(tile_id, tile, state.units)
            if (session["stage"] != "setup" or cid not in session["participants"]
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
        self._planning = planning
        if self._battle:
            sp = state.countries[cid].stockpile
            self._context = {
                "scenario": view["scenario_id"],
                "round": view["round_number"],
                "phase": view["phase"],
                "country": cid,
                "nations": {
                    k: {f: c[f] for f in ("status", "stress", "pressure_limit")}
                    for k, c in view["countries"].items()
                },
                "repair_stockpile": {"osr": sp.osr, "iron": sp.iron, "oil": sp.oil},
                "battle": self._battle,
                "task": "为本国在当前战场的全部参战棋子分配姿态。",
            }
            if isinstance(experience, list):
                cleaned_exp = [s.strip() for s in experience if isinstance(s, str) and s.strip()]
                if cleaned_exp:
                    self._context["experience"] = cleaned_exp
            return
        self._context = summarize(view, state, cid)
        if isinstance(memory, dict):
            cleaned_mem = {
                k: v for k, v in memory.items()
                if k in ("bids", "enemy_builds", "last_note", "last_reserve_reason") and v
            }
            if cleaned_mem:
                self._context["memory"] = cleaned_mem
        if isinstance(experience, list):
            cleaned_exp = [s.strip() for s in experience if isinstance(s, str) and s.strip()]
            if cleaned_exp:
                self._context["experience"] = cleaned_exp
        if isinstance(opponent_tendencies, list):
            cleaned_opp = [s.strip() for s in opponent_tendencies if isinstance(s, str) and s.strip()]
            if cleaned_opp:
                self._context["opponent_tendencies"] = cleaned_opp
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
        map_text = format_static_map(self._static_map)
        costs_json = json.dumps(self._unit_costs, ensure_ascii=False, separators=(",", ":"))
        return [{"role": "system", "content": _instructions(self._state.round_state.phase, map_text, costs_json)},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))}]

    def offline(self):
        if self._battle:
            return _offline_battle(self._battle, self._cid)
        if not self._planning:
            return _offline_production(self._state, self._context, self._unit_costs, self._cid)
        if self._context.get("can_surrender"):
            ai_total, ai_army, enemy_total, capital_lost = _ai_strength_summary(self._state, self._cid)
            if (ai_army == 0
                    or (ai_total <= 3 and ai_total * 3 <= enemy_total)
                    or (capital_lost and ai_total * 2 <= enemy_total)):
                return {"surrender": True, "plan_note": "兵力悬殊，无力再战。"}
        best, selected = -1, []
        for dest, orders, moving in _offline_attacks(self._state, self._cid, self._context):
            defense = sum(sum(u.strength.values()) for (owner, _), u in self._state.units.items()
                          if owner != self._cid and u.tile_id == dest)
            score = moving - defense + self._state.tiles[dest].victory_points
            if score > best:
                selected, best = orders, score
        return {"orders": selected, "oil_bid": min(int(best >= 0), self._context["max_bid"])}

    def _submit_plan(self, engine, answer):
        if isinstance(answer, dict) and "surrender" in answer and type(answer["surrender"]) is not bool:
            raise ValueError("Invalid surrender flag")
        if isinstance(answer, dict) and answer.get("surrender") is True:
            if not set(answer) <= {"surrender", "plan_note", "orders", "oil_bid", "reorg"}:
                raise ValueError("Invalid surrender plan")
            if not self._context.get("can_surrender"):
                raise ValueError("Surrender is not allowed in current situation")
            note = answer.get("plan_note", "")
            if not isinstance(note, str):
                raise ValueError("Invalid plan_note")
            note = note.strip()[:80]
            side = "axis" if self._cid in AXIS_COUNTRIES else "allies"
            label = _COUNTRY_LABELS_ZH.get(self._cid, self._cid)
            reason = f"{label}（AI）宣布投降：{note}" if note else f"{label}（AI）评估大势已去，宣布投降。"
            engine.surrender(side, reason=reason)
            result = {"surrender": True}
            if note:
                result["plan_note"] = note
            return result
        if not isinstance(answer, dict) or not {"orders", "oil_bid"} <= set(answer) <= {"orders", "oil_bid", "reorg", "plan_note", "surrender"}:
            raise ValueError("Invalid plan")
        bid, moves = answer["oil_bid"], answer["orders"]
        reorg = answer.get("reorg", [])
        note = answer.get("plan_note", "")
        if not isinstance(note, str):
            raise ValueError("Invalid plan_note")
        note = note.strip()[:80]
        if type(bid) is not int or not 0 <= bid <= self._context["max_bid"]:
            raise ValueError("Invalid oil bid")
        if not isinstance(moves, list) or len(moves) > self._context["max_orders"]:
            raise ValueError("Invalid number of orders")
        if not isinstance(reorg, list) or len(reorg) > 16:
            raise ValueError("Invalid reorg list")

        # Validate reorg + orders atomically on a sandbox copy before mutating the real engine.
        sandbox = GameEngine(engine.state)
        aliases: dict[str, str] = {}
        applied_reorg: list[dict] = []
        replay_ops: list[tuple] = []

        prefix = f"{self._cid}:"

        def resolve(uid):
            if uid in aliases:
                return aliases[uid]
            if uid.startswith(prefix):
                return uid[len(prefix):]
            return uid

        for step in reorg:
            if not isinstance(step, dict):
                raise ValueError("Invalid reorg step")
            op = step.get("op")
            if op == "merge":
                if set(step) != {"op", "from_unit_id", "to_unit_id"}:
                    raise ValueError("Invalid merge step")
                raw_src, raw_dst = step["from_unit_id"], step["to_unit_id"]
                if not isinstance(raw_src, str) or not isinstance(raw_dst, str):
                    raise ValueError("Invalid merge unit IDs")
                src_uid, dst_uid = resolve(raw_src), resolve(raw_dst)
                sandbox.merge_units(self._cid, src_uid, dst_uid)
                replay_ops.append(("merge", src_uid, dst_uid))
                applied_reorg.append({"op": "merge", "from_unit_id": src_uid, "to_unit_id": dst_uid})
            elif op == "split":
                if not {"op", "unit_id", "strength"} <= set(step) <= {"op", "unit_id", "strength", "as"}:
                    raise ValueError("Invalid split step")
                raw_uid, strength = step["unit_id"], step["strength"]
                alias = step.get("as")
                if not isinstance(raw_uid, str) or not isinstance(strength, dict) or not strength:
                    raise ValueError("Invalid split fields")
                if any(not isinstance(k, str) or type(v) is not int or v <= 0 for k, v in strength.items()):
                    raise ValueError("Invalid split strength")
                if alias is not None:
                    if (not isinstance(alias, str) or not alias.strip()
                            or alias in aliases or (self._cid, alias) in sandbox.state.units):
                        raise ValueError("Invalid split alias")
                src_uid = resolve(raw_uid)
                sandbox.split_unit(self._cid, src_uid, strength)
                new_id = sandbox.state.countries[self._cid].unit_ids[-1]
                if alias is not None:
                    aliases[alias] = new_id
                replay_ops.append(("split", src_uid, dict(strength)))
                applied_reorg.append({
                    "op": "split", "unit_id": src_uid, "strength": dict(strength), "new_unit_id": new_id,
                })
            else:
                raise ValueError("Unknown reorg op")

        orders = []
        seen = set()
        state = sandbox.state
        for move in moves:
            if not isinstance(move, dict) or set(move) != {"unit_id", "to_tile_id"}:
                raise ValueError("Invalid movement order")
            raw_uid, dest = move["unit_id"], move["to_tile_id"]
            if not isinstance(raw_uid, str) or not isinstance(dest, str):
                raise ValueError("Invalid command field")
            uid = resolve(raw_uid)
            if uid in seen:
                raise ValueError("Duplicate command")
            unit = state.units.get((self._cid, uid))
            if unit is None:
                raise ValueError("Unknown unit")
            path, _ = find_movement_route(
                self._cid, unit, dest, state.countries, state.tiles, state.units, state.railways,
                pact_active=state.pact_active, scenario_id=state.scenario_id,
            )
            if not path:
                raise ValueError(f"Illegal route for unit {raw_uid} ({unit.tile_id} -> {dest})")
            if _required_pinned_troops(
                unit, self._cid, state.tiles[unit.tile_id], state.units, pact_active=state.pact_active,
                next_tile=state.tiles[path[1]], countries=state.countries,
            ) >= sum(unit.strength.values()):
                raise ValueError(f"Unit {raw_uid} on {unit.tile_id} is fully pinned at start of movement")
            seen.add(uid)
            orders.append({"unit_id": uid, "to_tile_id": dest, "from_tile_id": unit.tile_id})

        saved_state = engine.state
        try:
            for item in replay_ops:
                if item[0] == "merge":
                    engine.merge_units(self._cid, item[1], item[2])
                else:
                    engine.split_unit(self._cid, item[1], item[2])
            engine.submit_planning(self._cid, bid, orders)
        except Exception:
            engine._state = saved_state
            raise
        result = {"orders": orders, "oil_bid": bid}
        if applied_reorg:
            result["reorg"] = applied_reorg
        if note:
            result["plan_note"] = note
        return result

    def validate(self, answer):
        if self._battle:
            return {"tile_id": self._battle["tile_id"],
                    "stances": _validate_battle_answer(self._cid, self._battle, answer)}
        raise ValueError("Validation only supported for battle decisions")

    def submit(self, engine, answer):
        if (engine.state.match_id != self._state.match_id
                or engine.state.round_state != self._state.round_state
                or engine.state.game_winner):
            raise ValueError("Stale decision")
        if self._battle:
            tid = self._battle["tile_id"]
            session = engine.state.combat_sessions.get(tid)
            if (session is None
                    or session["stage"] != "setup"
                    or self._cid not in session["participants"]
                    or self._cid in session["confirmed_countries"]
                    or _battle(session, engine.state, self._cid)["forces"][self._cid]
                    != self._battle["forces"][self._cid]):
                raise ValueError("Stale decision")
            return _submit_battle(engine, self._cid, self._battle, answer)
        if self._planning:
            if self._cid in engine.state.planning_bids or engine.state.turn_order_picker_queue:
                raise ValueError("Stale decision")
            return self._submit_plan(engine, answer)
        if engine.state.production_assigning or self._cid in engine.state.phase_confirmations:
            raise ValueError("Stale decision")
        choice = _production_order(engine.state, self._cid, self._context, self._unit_costs, answer)
        engine.submit_production(
            engine.state.round_state.officers.scheduler, self._cid, choice["units"],
            choice["relief_count"], choice["relief_payment"], allocations=choice["allocations"],
        )
        return choice
