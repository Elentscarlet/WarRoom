"""Eastern Front offline player. Only the scheduler may see the full match."""

from .resource_policy import flexible_payment
from ..game import combat_session as combat
from ..game.engine import GameEngine
from ..game.models import available_command_tokens
from ..game.movement import PinChoiceRequired, RouteChoiceRequired, are_enemies
from ..game.phases import Phase
from ..game.refit import MAX_UNIT_SIZE, _unit_type_for_troop, deployment_excess, naval_deploy_sea_tiles
from .decision import Decision


_TROOP_VALUE: dict[str, int] = {
    "CV": 108,
    "BB": 103,
    "CR": 72,
    "bmr": 56,
    "ftr": 46,
    "arm": 41,
    "SS": 41,
    "art": 26,
    "inf": 12,
}
_LOW_TO_HIGH_TROOPS: tuple[str, ...] = ("inf", "art", "arm", "SS", "ftr", "bmr", "CR", "BB", "CV")
_OFFENSIVE_STANCES = frozenset(("进攻", "空地支援", "战略轰炸", "对地", "对海", "对海轰炸"))


def _take(counts, amount, priority=None):
    result = {}
    keys = list(priority) if priority is not None else list(counts.keys())
    for k in counts:
        if k not in keys:
            keys.append(k)
    for key in keys:
        count = counts.get(key, 0)
        if amount and count:
            result[key] = min(amount, count)
            amount -= result[key]
    return result


def _army_reinforcement(stock, base, slots):
    """Cover missing ground types once, then reinforce a single main arm (1+1+N)."""
    troops = ("arm", "art", "inf")
    add = {}
    for k in troops:
        if slots and not base.get(k) and stock.get(k):
            add[k] = 1
            slots -= 1
    # Preserve an existing main arm in `base` before falling back to total count.
    for k in sorted(
        troops,
        key=lambda t: (
            1 if base.get(t, 0) >= 2 else 0,
            base.get(t, 0) + stock.get(t, 0),
            _TROOP_VALUE.get(t, 0),
        ),
        reverse=True,
    ):
        extra = min(slots, stock.get(k, 0) - add.get(k, 0))
        if extra:
            add[k] = add.get(k, 0) + extra
            slots -= extra
    return add


def _stack_combined_rank(strength: dict) -> tuple[int, int, int, int]:
    """Rank a ground stack by three-color coverage, 1+1+N shape, arm-main bonus, and size."""
    c_inf = int(strength.get("inf", 0))
    c_art = int(strength.get("art", 0))
    c_arm = int(strength.get("arm", 0))
    counts = sorted((c_inf, c_art, c_arm))
    kinds = (counts[0] > 0) + (counts[1] > 0) + (counts[2] > 0)
    is_11n = 2 if (kinds == 3 and counts[0] == 1 and counts[1] == 1 and counts[2] >= 3) else (
        1 if (kinds == 3 and counts[0] == 1 and counts[1] <= 2) else 0
    )
    arm_main = 1 if (kinds == 3 and c_arm == counts[2]) else 0
    return (kinds, is_11n, arm_main, counts[0] + counts[1] + counts[2])


def _move(engine, actor, cid, index):
    choices = {}
    chosen_path = None
    while True:
        try:
            engine.execute_movement_order(actor, cid, index, leave_by_tile=choices, path=chosen_path)
            return
        except RouteChoiceRequired as exc:
            opts = exc.info.get("options") or []
            if not opts or chosen_path is not None:
                break
            best_opt = min(opts, key=lambda o: (int(o.get("enemy_ships", 0)), str(o.get("mid_tile_id", ""))))
            chosen_path = list(best_opt["path"])
        except PinChoiceRequired as exc:
            info = exc.info
            if info["tile_id"] in choices:
                break
            # Leave cheaper infantry behind first so high-value armor/artillery can advance.
            choices[info["tile_id"]] = _take(info["strength"], info["must_leave"], _LOW_TO_HIGH_TROOPS)
        except ValueError:
            # A previous move can invalidate a planned destination.
            break
    engine.skip_movement_order(actor, cid, index)


def _pick_repair_action(session, state, cid, *, adaptive=False):
    """Pick the highest-value worthwhile damaged unit (hp == 1 < max_hp) and cheapest resource."""
    country = state.countries.get(cid)
    if country is None:
        return None
    side = combat._side_of(cid)
    has_port = bool(session.get("is_sea")) and combat._has_port_support(
        session["tile_id"], side, state.countries, state.tiles
    )
    damaged = [
        tok for tok in session.get("tokens", [])
        if tok.get("country_id") == cid
        and not tok.get("escaped", False)
        and tok.get("troop") != "SS"
        and int(tok.get("hp", 0)) == 1
        and int(tok.get("hp", 0)) < int(tok.get("max_hp", 0))
    ]
    if not damaged:
        return None
    damaged.sort(key=lambda t: (-_TROOP_VALUE.get(t["troop"], 0), t["troop"], t["stance"]))
    sp = country.stockpile
    for tok in damaged:
        troop = tok["troop"]
        if has_port and troop in ("BB", "CV", "CR"):
            return troop, tok["stance"], "osr"
        val = _TROOP_VALUE.get(troop, 0)
        if adaptive:
            allowed = ["osr"]
            if val >= 26 or sp.iron > 2 * sp.oil + 4:
                allowed.append("iron")
            if val >= 41:
                allowed.append("oil")
            payment = flexible_payment(state, cid, 1, allowed)
            if payment:
                return troop, tok["stance"], next(iter(payment))
            continue
        if sp.osr > 0:
            return troop, tok["stance"], "osr"
        if val >= 26 and sp.iron > 0:
            return troop, tok["stance"], "iron"
        if val >= 41 and sp.oil > 0:
            return troop, tok["stance"], "oil"
    return None


def _pick_hit_target(tokens, color, stage, hits):
    """Select the highest-value enemy token to hit for the engine's active color."""
    valid = [
        tok for tok in tokens
        if int(tok["hp"]) > 0
        and not tok.get("escaped", False)
        and combat._can_hit_token(color, tok, stage)
    ]
    if not valid:
        return None
    # Engine requires hitting a lowest-HP eligible token within each (troop, stance) slot.
    slot_min_hp: dict[tuple[str, str], int] = {}
    for tok in valid:
        key = (tok["troop"], tok["stance"])
        hp = int(tok["hp"])
        if key not in slot_min_hp or hp < slot_min_hp[key]:
            slot_min_hp[key] = hp
    valid = [tok for tok in valid if int(tok["hp"]) == slot_min_hp[(tok["troop"], tok["stance"])]]
    if color == "white":
        # White only hits eligible hp==1 targets; kill the highest-value unit to deny repair.
        return max(
            valid,
            key=lambda t: (
                _TROOP_VALUE.get(t["troop"], 0),
                1 if t.get("stance") in _OFFENSIVE_STANCES else 0,
                t.get("unit_id", ""),
            ),
        )
    if color == "black":
        # Note: engine resolves black before white. Use remaining black/white synergy smartly.
        rem_black = int(hits.get("black", 0))
        rem_white = int(hits.get("white", 0))
        existing_white = sum(
            1 for tok in tokens
            if int(tok["hp"]) > 0
            and not tok.get("escaped", False)
            and combat._can_hit_token("white", tok, stage)
        )
        need_white_setup = rem_white > existing_white

        def _black_score(tok):
            hp = int(tok["hp"])
            val = _TROOP_VALUE.get(tok["troop"], 0)
            offensive = 1 if tok.get("stance") in _OFFENSIVE_STANCES else 0
            white_eligible_after = (
                hp == 2
                and tok["troop"] != "SS"
                and not (tok["troop"] == "inf" and tok.get("stance") == "进攻")
            )
            if need_white_setup and white_eligible_after:
                # Dropping a high-value hp==2 unit to hp==1 immediately unlocks a waiting white kill.
                score = val * 1.45
            elif hp == 1:
                # Avoid stealing a white-eligible target if white will have nothing else to hit.
                if rem_white > 0 and existing_white <= rem_white and combat._can_hit_token("white", tok, stage):
                    score = val * 0.55
                else:
                    score = val * 1.25
            elif hp == 2:
                can_finish = (rem_black >= 2) or (rem_white >= 1 and white_eligible_after)
                score = val * (1.10 if can_finish else 0.70)
            else:
                # hp == 3 auto-heals from 2 -> 3 at battle end unless pushed to <= 1.
                can_wound_to_one = (rem_black >= 2)
                score = val * (0.65 if can_wound_to_one else 0.25)
            return (score, val, -hp, offensive, tok.get("unit_id", ""))

        return max(valid, key=_black_score)

    # Regular colors (yellow / blue / green / red):
    # Prioritize permanent kills (hp==1) on highest-value targets, else focus fire on lowest hp.
    def _color_score(tok):
        hp = int(tok["hp"])
        val = _TROOP_VALUE.get(tok["troop"], 0)
        offensive = 1 if tok.get("stance") in _OFFENSIVE_STANCES else 0
        return (1 if hp == 1 else 0, val if hp == 1 else 0, -hp, val, offensive, tok.get("unit_id", ""))

    return max(valid, key=_color_score)


def _pick_bomb_target(targets, tile):
    """Prioritize destroying high-value builds > scarce enemy resources > factory infrastructure."""
    res_priority = {"oil": 95, "iron": 80, "osr": 55}

    def _score(target):
        kind, key = target
        if kind == "deployment":
            return (100 + _TROOP_VALUE.get(key, 10), key)
        if kind == "resource":
            return (res_priority.get(key, 50), key)
        if kind == "infrastructure":
            return (90 if (tile.can_produce_units and tile.bomb_tokens < 3) else 65, key)
        return (0, key)

    return max(targets, key=_score)


def _pick_air_landing_tile(state, cid, valid_tiles, *, staging=None):
    """Choose the safest friendly landing tile (non-contested, garrisoned, away from enemy armies)."""
    def _score(tid):
        tile = state.tiles[tid]
        friendly_army = sum(
            sum(u.strength.values())
            for (owner, _), u in state.units.items()
            if owner == cid and u.tile_id == tid and u.unit_type.value == "army"
        )
        adj_enemy_army = sum(
            sum(u.strength.values())
            for (owner, _), u in state.units.items()
            if are_enemies(cid, owner)
            and u.tile_id in tile.neighbor_ids
            and u.unit_type.value == "army"
        )
        score = 0
        if tile.in_conflict:
            score -= 1000
        score += min(friendly_army, 8) * 12
        score -= adj_enemy_army * 10
        if friendly_army == 0 and adj_enemy_army > 0:
            score -= 120
        if tile.is_capital:
            score += 25
        if tile.can_produce_units:
            score += 15
        # Preserve a deliberate ferry flight unless enemy movement has made
        # the planned base unsafe. Normal sorties still use the safety score.
        if tid == staging and not tile.in_conflict and not adj_enemy_army:
            score += 150
        return (score, tid)

    return max(valid_tiles, key=_score)


def _should_escort(session, cid, escort):
    """Use a full-HP cruiser escort to save a low-HP capital ship (BB/CV) from lethal/severe damage."""
    side = combat._side_of(cid)
    by_side = combat._tokens_by_side(session)
    target = next(
        (
            t for t in by_side[side]
            if t.get("token_id") == escort.get("token_id")
            and int(t.get("hp", 0)) > 0
            and not t.get("escaped", False)
        ),
        None,
    )
    if target is None or int(target["hp"]) >= 3:
        # Capital ship at hp==3 drops to 2 and auto-heals to 3 for free.
        return False
    return any(
        t["country_id"] == cid
        and t["troop"] == "CR"
        and t["stance"] == "护航"
        and int(t["hp"]) >= 2
        and not t.get("escaped", False)
        for t in by_side[side]
    )


def _pick_sub_retreat_tile(session, state, cid):
    """Choose the safest adjacent sea tile for escaped submarines (prefer enemy-free tiles)."""
    opts = combat.escaped_sub_options(
        session, state.countries, state.tiles, state.scenario_id, units=state.units
    )
    info = opts.get(cid)
    if not info:
        return None
    valid = info.get("valid_tiles", [])
    if not valid:
        return None

    def _score(tid):
        tile = state.tiles[tid]
        enemy_navy = sum(
            sum(u.strength.values())
            for (owner, _), u in state.units.items()
            if are_enemies(cid, owner, pact_active=state.pact_active)
            and u.tile_id == tid
            and u.unit_type.value == "navy"
            and not u.dived
        )
        friendly_navy = sum(
            sum(u.strength.values())
            for (owner, _), u in state.units.items()
            if not are_enemies(cid, owner, pact_active=state.pact_active)
            and u.tile_id == tid
            and u.unit_type.value == "navy"
        )
        enemy_convoys = sum(
            1 for conv in tile.convoys
            if are_enemies(cid, conv.country_id, pact_active=state.pact_active)
            and (conv.resources.oil + conv.resources.iron + conv.resources.osr) > 0
        )
        score = -enemy_navy * 100
        if tile.in_conflict:
            score -= 50
        score += min(friendly_navy, 4) * 10
        if enemy_navy == 0 and enemy_convoys > 0:
            score += 20
        return (score, tid)

    return max(valid, key=_score)


def _fight(engine, cid, tid, session, *, adaptive=False, micro_solver=False):
    side = combat._side_of(cid)
    enemy = "axis" if side == "allies" else "allies"
    stage = session["stage"]
    if stage == "done":
        if not session.get("controller_candidates") and cid not in session.get("repair_confirmations", []):
            repair = _pick_repair_action(session, engine.state, cid, adaptive=adaptive)
            if repair is not None:
                troop, stance, res = repair
                engine.combat_repair_unit(cid, tid, troop, stance, res)
                return
            if cid not in session.get("escaped_sub_retreats", {}):
                retreat_dest = _pick_sub_retreat_tile(session, engine.state, cid)
                if retreat_dest is not None:
                    engine.combat_retreat_sub(cid, tid, retreat_dest)
                    return
        needs_confirmation = (
            cid in combat.countries_needing_repair_decision(session, engine.state.countries)
            or cid in combat.countries_needing_sub_retreat(
                session,
                engine.state.countries,
                engine.state.tiles,
                engine.state.scenario_id,
                units=engine.state.units,
            )
        )
        if session["participants"] == [cid] or (
                needs_confirmation and cid not in session.get("repair_confirmations", [])):
            engine.combat_finalize(tid, country_id=cid)
        return
    escort = session.get("pending_escort_target")
    if escort:
        if escort["side"] == side:
            intercept = None
            if micro_solver:
                try:
                    from rl.east_v3.combat_solver import solve_escort_decision
                    intercept = solve_escort_decision(session, cid, escort)
                except ImportError:
                    intercept = None
            if intercept is None:
                intercept = _should_escort(session, cid, escort)
            if intercept:
                engine.combat_assign_hit(cid, tid, escort["color"], "CR", "护航", actor_country_id=cid)
            else:
                engine.combat_decline_escort(cid, tid)
            engine.combat_auto_roll(tid)
        return
    bomb = session.get("pending_bombing")
    if bomb:
        if bomb["side"] == side:
            state = engine.state
            targets = (
                bomb.get("options")
                or combat._bomb_targets(
                    session, side, bomb["color"], state.countries, state.tiles, state.pending_deployments
                )
                or [["miss", ""]]
            )
            chosen = None
            if micro_solver:
                try:
                    from rl.east_v3.combat_solver import solve_bomb_target
                    chosen = solve_bomb_target(targets, state.tiles[tid], state.pending_deployments)
                except ImportError:
                    chosen = None
            if chosen is None:
                chosen = _pick_bomb_target(targets, state.tiles[tid])
            engine.combat_assign_bombing_die(cid, tid, bomb["color"], *chosen)
            engine.combat_auto_roll(tid)
        return
    if int((session.get("pending_bombing_black") or {}).get(side, 0)) > 0:
        state = engine.state
        targets = (
            combat._bomb_targets(
                session, side, "black", state.countries, state.tiles, state.pending_deployments
            )
            or [["miss", ""]]
        )
        chosen = None
        if micro_solver:
            try:
                from rl.east_v3.combat_solver import solve_bomb_target
                chosen = solve_bomb_target(targets, state.tiles[tid], state.pending_deployments)
            except ImportError:
                chosen = None
        if chosen is None:
            chosen = _pick_bomb_target(targets, state.tiles[tid])
        engine.combat_assign_bombing_die(cid, tid, "black", *chosen)
        engine.combat_auto_roll(tid)
        return
    hits = session["pending_hits"].get(enemy, {})
    color = next((c for c in combat.COLORS if hits.get(c)), None)
    if color:
        tok = None
        if micro_solver:
            try:
                from rl.east_v3.combat_solver import solve_hit_allocation
                tok = solve_hit_allocation(session, enemy, stage, hits)
            except ImportError:
                tok = None
        if tok is None:
            tokens = combat._tokens_by_side(session)[enemy]
            tok = _pick_hit_target(tokens, color, stage, hits)
        if tok:
            engine.combat_assign_hit(tok["country_id"], tid, color, tok["troop"],
                                     tok["stance"], actor_country_id=cid, unit_id=tok["unit_id"])
            engine.combat_auto_roll(tid)
    elif session["participants"] == [cid]:
        engine.combat_roll_or_advance(tid, country_id=cid)
        engine.combat_auto_roll(tid)


def _assign_production(engine, actor, cid):
    state = engine.state
    country = state.countries[cid]
    sites = [t for t in country.tile_ids if state.tiles[t].can_produce_units
             and not state.tiles[t].in_conflict]
    for troop, count in state.production_pool.get(cid, {}).items():
        if count:
            for tid in sites:
                try:
                    engine.assign_production_unit(cid, tid, troop)
                    return
                except ValueError:
                    continue
            engine.discard_production_unit(cid, troop)
            return
    engine.finish_production_assignment(actor, cid)


def _offline(engine, cid, on_offline, tid=None, apply_policy=None):
    state = engine.state
    decision = Decision(state, cid, tid)
    applied = apply_policy(engine, decision) if apply_policy else None
    if applied is not None:
        answer, selected = applied
    else:
        answer = decision.offline()
        try:
            selected = decision.submit(engine, answer)
        except ValueError:
            answer = decision._safe_fallback()
            selected = decision.submit(engine, answer)
    if on_offline:
        on_offline(state, cid, decision, answer, selected)


def _step(
    engine,
    cid,
    on_offline=None,
    defer=None,
    apply_policy=None,
    *,
    adaptive=False,
    tree_rebase=False,
    micro_solver=False,
    movement_search=False,
):
    state = engine.state
    actor = state.round_state.officers.scheduler
    phase = state.round_state.phase
    country = state.countries[cid]
    if phase == Phase.PLANNING:
        queue = state.turn_order_picker_queue
        if queue and queue[0] == cid:
            slot_idx = state.turn_order.index(None)
            if movement_search:
                try:
                    from rl.east_v3.search import choose_turn_order_slot
                    slot_idx = choose_turn_order_slot(state, cid)
                except ImportError:
                    pass
            engine.pick_turn_order_slot(actor, cid, slot_idx)
        elif cid not in state.planning_bids:
            _offline(engine, cid, on_offline, apply_policy=apply_policy)
        return
    if phase == Phase.MOVEMENT:
        if (0 <= state.movement_turn_index < len(state.turn_order)
                and state.turn_order[state.movement_turn_index] == cid):
            if movement_search:
                action = None
                try:
                    from rl.east_v3.movement_search import next_movement_action
                    action = next_movement_action(state, cid)
                except ImportError:
                    action = None
                if action is not None:
                    idx = int(action["order_index"])
                    if action["action"] == "skip":
                        engine.skip_movement_order(actor, cid, idx)
                        return
                    try:
                        engine.execute_movement_order(
                            actor,
                            cid,
                            idx,
                            leave_by_tile=action.get("leave_by_tile") or {},
                            path=action.get("path"),
                        )
                        return
                    except ValueError:
                        pass
            _move(engine, actor, cid, state.movement_order_states[cid].index("pending"))
        return
    if cid in state.phase_confirmations:
        return
    if phase == Phase.CARRIER_AIRCRAFT:
        engine.finish_carrier_phase(actor, cid)
    elif phase == Phase.COMBAT:
        for tid, session in state.combat_sessions.items():
            if cid in session["participants"]:
                if session["stage"] == "setup":
                    if cid in session["confirmed_countries"]:
                        continue
                    if session["participants"] == [cid]:
                        # Empty province garrison rolls have no opposing formation.
                        # The default bomber stance would destroy our own future spoils.
                        if adaptive and not session["is_sea"]:
                            tokens = session["tokens"]
                            bombers = sum(t["troop"] == "bmr" for t in tokens)
                            ground = any(t["troop"] in ("inf", "art", "arm") for t in tokens)
                            if bombers and ground and any(
                                owner != cid and any(sites.get(tid, {}).values())
                                for owner, sites in state.pending_deployments.items()
                            ):
                                engine.combat_set_stance(cid, tid, [
                                    {"troop": "bmr", "to_stance": "空地支援", "count": bombers}
                                ])
                        engine.combat_confirm(cid, tid, True)
                        engine.combat_auto_roll(tid)
                        return
                    if defer and defer(engine, cid, tid):
                        if any(p != cid and p not in session["confirmed_countries"] for p in session["participants"]):
                            continue
                        return
                    _offline(engine, cid, on_offline, tid, apply_policy)
                    return
                _fight(engine, cid, tid, session, adaptive=adaptive, micro_solver=micro_solver)
                if state is not engine.state:
                    return
        conflicts = [tid for tid, t in state.tiles.items() if t.in_conflict and not t.conflict_flipped]
        # A garrison roll on an empty enemy province has no human participant.
        for tid in conflicts:
            if tid not in state.combat_sessions and not state.tiles[tid].is_sea:
                present = {owner for (owner, _), u in state.units.items()
                           if u.tile_id == tid and sum(u.strength.values()) > 0}
                if present == {cid}:
                    engine.combat_open_session(tid)
                    return
        if conflicts:
            return
        raids = state._compute_pending_sea_raids()
        for raid in raids:
            if cid in raid["raider_countries"]:
                engine.execute_sea_raid(raid["sea_tile_id"])
                return
        if not raids:
            engine.finish_combat_phase(actor, cid)
    elif phase == Phase.REFIT_DEPLOY:
        for air in state.to_snapshot(country.player_id)["refit_pending_air"]:
            if air["country_id"] == cid and air["valid_tiles"]:
                staging = None
                if tree_rebase and not any(
                    r.get("tile_id") == air["tile_id"] and r.get("round") == state.round_state.round_number
                    for r in state.battle_reports
                ):
                    staging = air["tile_id"]
                best_tile = _pick_air_landing_tile(state, cid, air["valid_tiles"], staging=staging)
                engine.land_air_unit(cid, air["unit_id"], best_tile)
                return
        for tid, troops in state.pending_deployments.get(cid, {}).items():
            if sum(troops.values()):
                if deployment_excess(state.tiles[tid], troops):
                    cheapest = min((k for k, n in troops.items() if n), key=lambda k: _TROOP_VALUE.get(k, 0))
                    engine.destroy_pending_deployment(cid, tid, cheapest)
                else:
                    branch = _unit_type_for_troop(next(k for k, n in troops.items() if n))
                    group = {k: n for k, n in troops.items() if _unit_type_for_troop(k) == branch}
                    valid_tiles = set(naval_deploy_sea_tiles(tid, state.tiles)) if branch.value == "navy" else {tid}
                    candidates = [
                        (sum(u.strength.values()), uid)
                        for (owner, uid), u in state.units.items()
                        if owner == cid and u.unit_type == branch and u.tile_id in valid_tiles
                        and not u.is_carrier_air and 0 < sum(u.strength.values()) < MAX_UNIT_SIZE
                    ]
                    if candidates:
                        if adaptive and branch.value == "army":
                            def _cand_key(pair):
                                c_sz, c_uid = pair
                                base = state.units[cid, c_uid].strength
                                inc = _army_reinforcement(group, base, MAX_UNIT_SIZE - c_sz)
                                merged = {k: base.get(k, 0) + inc.get(k, 0) for k in ("inf", "art", "arm")}
                                return (_stack_combined_rank(merged), c_sz, c_uid)
                            size, target_uid = max(candidates, key=_cand_key)
                            base = state.units[cid, target_uid].strength
                            add = _army_reinforcement(group, base, MAX_UNIT_SIZE - size)
                        else:
                            size, target_uid = max(candidates)
                            add = _take(group, MAX_UNIT_SIZE - size)
                        engine.deploy_add_to_unit(cid, tid, target_uid, add)
                    elif available_command_tokens(cid, branch, state.units) > 0:
                        add = (_army_reinforcement(group, {}, MAX_UNIT_SIZE)
                               if adaptive and branch.value == "army" else _take(group, MAX_UNIT_SIZE))
                        engine.deploy_create_unit(cid, tid, add)
                    else:
                        # Rulebook p. 20 Step 2.5: try merging same-branch stacks elsewhere first to free a token.
                        freed = False
                        by_tile: dict[str, list[tuple[int, str]]] = {}
                        for (owner, uid), u in state.units.items():
                            total = sum(u.strength.values())
                            if owner == cid and u.unit_type == branch and total > 0 and not u.is_carrier_air:
                                by_tile.setdefault(u.tile_id, []).append((total, uid))
                        for items in by_tile.values():
                            if len(items) < 2:
                                continue
                            items.sort(key=lambda pair: (-pair[0], pair[1]))
                            for i, (dst_size, dst_uid) in enumerate(items):
                                for src_size, src_uid in reversed(items[i + 1:]):
                                    if dst_size + src_size <= MAX_UNIT_SIZE:
                                        engine.merge_units(cid, src_uid, dst_uid)
                                        freed = True
                                        break
                                if freed:
                                    break
                            if freed:
                                break
                        if not freed:
                            cheapest = min((k for k, n in group.items() if n), key=lambda k: _TROOP_VALUE.get(k, 0))
                            engine.destroy_pending_deployment(cid, tid, cheapest)
                return
        by_tile_branch: dict[tuple[str, object], list[tuple[int, str]]] = {}
        for (owner, uid), u in state.units.items():
            total = sum(u.strength.values())
            if owner == cid and total > 0 and not u.is_carrier_air:
                by_tile_branch.setdefault((u.tile_id, u.unit_type), []).append((total, uid))
        for (tid_m, branch_m), items in by_tile_branch.items():
            if len(items) < 2:
                continue
            if adaptive and branch_m.value == "army":
                best_pair = None
                for i, (s1, u1) in enumerate(items):
                    for s2, u2 in items[i + 1:]:
                        if s1 + s2 > MAX_UNIT_SIZE:
                            continue
                        dst_uid, src_uid = (u1, u2) if (s1, u1) >= (s2, u2) else (u2, u1)
                        st1 = state.units[cid, dst_uid].strength
                        st2 = state.units[cid, src_uid].strength
                        merged = {k: st1.get(k, 0) + st2.get(k, 0) for k in ("inf", "art", "arm")}
                        rank = (_stack_combined_rank(merged), s1 + s2, dst_uid)
                        if best_pair is None or rank > best_pair[0]:
                            best_pair = (rank, src_uid, dst_uid)
                if best_pair is not None:
                    engine.merge_units(cid, best_pair[1], best_pair[2])
                    return
                continue
            items.sort(key=lambda pair: (-pair[0], pair[1]))
            for i, (dst_size, dst_uid) in enumerate(items):
                for src_size, src_uid in reversed(items[i + 1:]):
                    if dst_size + src_size <= MAX_UNIT_SIZE:
                        engine.merge_units(cid, src_uid, dst_uid)
                        return
        engine.finish_refit_phase(actor, cid)
    elif phase == Phase.MORALE:
        if not state.morale_resolving_penalties:
            engine.resolve_morale(actor, cid)
        elif state.pending_resource_discard.get(cid):
            stock = {k: getattr(country.stockpile, k) for k in ("osr", "iron", "oil")}
            count = state.pending_resource_discard[cid]
            payment = flexible_payment(state, cid, count) if adaptive else _take(stock, count)
            engine.discard_morale_resources(cid, payment)
        elif state.pending_desertions.get(cid):
            tile_ground: dict[tuple[str, str], int] = {}
            if adaptive:
                for (owner, _), unit in state.units.items():
                    if owner == cid and unit.unit_type.value == "army":
                        for tr, cnt in unit.strength.items():
                            if cnt > 0:
                                tile_ground[unit.tile_id, tr] = tile_ground.get((unit.tile_id, tr), 0) + cnt
            choices = [
                (
                    1 if (adaptive and unit.unit_type.value == "army" and tile_ground.get((unit.tile_id, troop), 0) == 1) else 0,
                    _TROOP_VALUE.get(troop, 0),
                    uid,
                    troop,
                )
                for (owner, uid), unit in state.units.items()
                if owner == cid
                for troop, cnt in unit.strength.items()
                if cnt > 0
            ]
            if choices:
                _, _, uid, troop = min(choices)
                engine.desert_morale_troop(cid, uid, troop)
                return
        else:
            engine.finish_morale_penalties(actor, cid)
    elif phase == Phase.PRODUCTION:
        if state.production_assigning:
            _assign_production(engine, actor, cid)
        else:
            _offline(engine, cid, on_offline, apply_policy=apply_policy)


def advance(
    engine: GameEngine,
    cid: str,
    *,
    defer=None,
    on_offline=None,
    apply_policy=None,
    adaptive=False,
    controller=None,
    tree_rebase=False,
    micro_solver=False,
    movement_search=False,
) -> None:
    """Process one decision at a time until the next human input."""
    for _ in range(512):
        before = engine.state
        if before.game_winner:
            return
        phase = before.round_state.phase
        needs_choice = (
            (phase == Phase.PLANNING and not before.turn_order_picker_queue and cid not in before.planning_bids)
            or (phase == Phase.PRODUCTION and not before.production_assigning and cid not in before.phase_confirmations)
        )
        if needs_choice and defer is not None and defer(engine, cid):
            return
        if controller is not None:
            controller.act(engine, cid, on_offline=on_offline)
        else:
            _step(
                engine,
                cid,
                on_offline,
                defer,
                apply_policy,
                adaptive=adaptive,
                tree_rebase=tree_rebase,
                micro_solver=micro_solver,
                movement_search=movement_search,
            )
        if engine.state is before:
            return
    raise RuntimeError("AI decision limit exceeded")
