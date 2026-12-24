"""Eastern Front offline player. Only the scheduler may see the full match."""

from ..game import combat_session as combat
from ..game.engine import GameEngine
from ..game.movement import PinChoiceRequired
from ..game.phases import Phase
from ..game.refit import MAX_UNIT_SIZE, _unit_type_for_troop, deployment_excess, naval_deploy_sea_tiles
from .decision import Decision


def _take(counts, amount):
    result = {}
    for key, count in counts.items():
        if amount and count:
            result[key] = min(amount, count)
            amount -= result[key]
    return result


def _move(engine, actor, cid, index):
    choices = {}
    while True:
        try:
            engine.execute_movement_order(actor, cid, index, leave_by_tile=choices)
            return
        except PinChoiceRequired as exc:
            info = exc.info
            if info["tile_id"] in choices:
                break
            choices[info["tile_id"]] = _take(info["strength"], info["must_leave"])
        except ValueError:
            # A previous move can invalidate a planned destination.
            break
    engine.skip_movement_order(actor, cid, index)


def _fight(engine, cid, tid, session):
    side = combat._side_of(cid)
    enemy = "axis" if side == "allies" else "allies"
    stage = session["stage"]
    if stage == "done":
        needs_confirmation = cid in combat.countries_needing_repair_decision(session, engine.state.countries)
        if session["participants"] == [cid] or (
                needs_confirmation and cid not in session.get("repair_confirmations", [])):
            engine.combat_finalize(tid, country_id=cid)
        return
    escort = session.get("pending_escort_target")
    if escort:
        if escort["side"] == side:
            engine.combat_decline_escort(cid, tid)
            engine.combat_auto_roll(tid)
        return
    bomb = session.get("pending_bombing")
    if bomb and bomb["side"] == side:
        state = engine.state
        targets = combat._bomb_targets(session, side, bomb["color"], state.countries,
                                       state.tiles, state.pending_deployments)
        if targets:
            engine.combat_assign_bombing_die(cid, tid, bomb["color"], *targets[0])
            engine.combat_auto_roll(tid)
        return
    hits = session["pending_hits"].get(enemy, {})
    color = next((c for c in combat.COLORS if hits.get(c)), None)
    if color:
        tokens = combat._tokens_by_side(session)[enemy]
        tok = combat._pick_lowest_hp_token(tokens, color, stage)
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


def _offline(engine, cid, on_offline, tid=None):
    state = engine.state
    decision = Decision(state, cid, tid)
    answer = decision.offline()
    selected = decision.submit(engine, answer)
    if on_offline:
        on_offline(state, cid, decision, answer, selected)


def _step(engine, cid, on_offline=None, defer=None):
    state = engine.state
    actor = state.round_state.officers.scheduler
    phase = state.round_state.phase
    country = state.countries[cid]
    if phase == Phase.PLANNING:
        queue = state.turn_order_picker_queue
        if queue and queue[0] == cid:
            engine.pick_turn_order_slot(actor, cid, state.turn_order.index(None))
        elif cid not in state.planning_bids:
            _offline(engine, cid, on_offline)
        return
    if phase == Phase.MOVEMENT:
        if (0 <= state.movement_turn_index < len(state.turn_order)
                and state.turn_order[state.movement_turn_index] == cid):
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
                        engine.combat_confirm(cid, tid, True)
                        engine.combat_auto_roll(tid)
                        return
                    if defer and defer(engine, cid, tid):
                        if any(p != cid and p not in session["confirmed_countries"] for p in session["participants"]):
                            continue
                        return
                    _offline(engine, cid, on_offline, tid)
                    return
                _fight(engine, cid, tid, session)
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
                engine.land_air_unit(cid, air["unit_id"], air["valid_tiles"][0])
                return
        for tid, troops in state.pending_deployments.get(cid, {}).items():
            if sum(troops.values()):
                if deployment_excess(state.tiles[tid], troops):
                    engine.destroy_pending_deployment(cid, tid, next(k for k in troops if troops[k]))
                else:
                    branch = _unit_type_for_troop(next(k for k, n in troops.items() if n))
                    group = {k: n for k, n in troops.items() if _unit_type_for_troop(k) == branch}
                    valid_tiles = set(naval_deploy_sea_tiles(tid, state.tiles)) if branch.value == "navy" else {tid}
                    candidates = [
                        (sum(u.strength.values()), uid)
                        for (owner, uid), u in state.units.items()
                        if owner == cid and u.unit_type == branch and u.tile_id in valid_tiles
                        and 0 < sum(u.strength.values()) < MAX_UNIT_SIZE
                    ]
                    if candidates:
                        size, target_uid = max(candidates)
                        engine.deploy_add_to_unit(cid, tid, target_uid, _take(group, MAX_UNIT_SIZE - size))
                    else:
                        engine.deploy_create_unit(cid, tid, _take(group, MAX_UNIT_SIZE))
                return
        by_tile_branch: dict[tuple[str, object], list[tuple[int, str]]] = {}
        for (owner, uid), u in state.units.items():
            total = sum(u.strength.values())
            if owner == cid and total > 0 and not u.is_carrier_air:
                by_tile_branch.setdefault((u.tile_id, u.unit_type), []).append((total, uid))
        for items in by_tile_branch.values():
            if len(items) < 2:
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
            engine.discard_morale_resources(cid, _take(stock, state.pending_resource_discard[cid]))
        elif state.pending_desertions.get(cid):
            for (owner, uid), unit in state.units.items():
                if owner == cid and sum(unit.strength.values()):
                    engine.desert_morale_troop(cid, uid, next(k for k in unit.strength if unit.strength[k]))
                    return
        else:
            engine.finish_morale_penalties(actor, cid)
    elif phase == Phase.PRODUCTION:
        if state.production_assigning:
            _assign_production(engine, actor, cid)
        else:
            _offline(engine, cid, on_offline)


def advance(engine: GameEngine, cid: str, *, defer=None, on_offline=None) -> None:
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
        _step(engine, cid, on_offline, defer)
        if engine.state is before:
            return
    raise RuntimeError("AI decision limit exceeded")
