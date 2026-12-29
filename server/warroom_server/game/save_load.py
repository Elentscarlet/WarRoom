from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from ..scenarios import get_data_dir, _read_config, _load_railways
from .engine import GameEngine
from .models import Convoy, Country, CountryStatus, Port, Resources, Tile, Unit, UnitType
from .phases import OfficerAssignments, Phase, RoundState
from .state import MatchState

SAVE_FORMAT_VERSION = 1


def _res_to_dict(r: Resources) -> dict[str, int]:
    return {"oil": int(r.oil), "iron": int(r.iron), "osr": int(r.osr)}


def _res_from_dict(d: dict[str, Any]) -> Resources:
    return Resources(
        oil=int(d.get("oil", 0)),
        iron=int(d.get("iron", 0)),
        osr=int(d.get("osr", 0)),
    )


def _port_to_dict(p: Port) -> dict[str, Any]:
    return {
        "sea_tile": p.sea_tile,
        "production": _res_to_dict(p.production),
    }


def _port_from_dict(d: dict[str, Any]) -> Port:
    return Port(
        sea_tile=str(d["sea_tile"]),
        production=_res_from_dict(d.get("production", {})),
    )


def _convoy_to_dict(c: Convoy) -> dict[str, Any]:
    return {
        "country_id": c.country_id,
        "sea_tile": c.sea_tile,
        "resources": _res_to_dict(c.resources),
    }


def _convoy_from_dict(d: dict[str, Any]) -> Convoy:
    return Convoy(
        country_id=str(d["country_id"]),
        sea_tile=str(d["sea_tile"]),
        resources=_res_from_dict(d.get("resources", {})),
    )


def serialize_match_state(
    state: MatchState,
    *,
    mode: str = "solo",
    name: str = "",
) -> dict[str, Any]:
    """Serialize a full authoritative MatchState into a JSON-compatible save dict."""
    saved_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    officers = state.round_state.officers

    serialized_state: dict[str, Any] = {
        "version": int(state.version),
        "scenario_id": state.scenario_id,
        "round_state": {
            "round_number": int(state.round_state.round_number),
            "phase": state.round_state.phase.name,
            "officers": {
                "scheduler": officers.scheduler,
                "planning": officers.planning,
                "combat": officers.combat,
                "economy_morale_production": officers.economy_morale_production,
            },
        },
        "countries": {
            cid: {
                "player_id": c.player_id,
                "status": c.status.value,
                "income": _res_to_dict(c.income),
                "unit_ids": list(c.unit_ids),
                "tile_ids": list(c.tile_ids),
                "pressure_limit": int(c.pressure_limit),
                "stress": int(c.stress),
                "reached_red_zone": c.reached_red_zone,
                "medals": int(c.medals),
                "max_planning_orders": int(c.max_planning_orders),
                "base_max_orders": int(c.base_max_orders),
                "stockpile": _res_to_dict(c.stockpile),
                "can_gain_oil": bool(c.can_gain_oil),
                "is_collapsed": bool(c.is_collapsed),
            }
            for cid, c in state.countries.items()
        },
        "tiles": {
            tid: {
                "id": t.id,
                "neighbor_ids": list(t.neighbor_ids),
                "victory_points": int(t.victory_points),
                "base_production": _res_to_dict(t.base_production),
                "can_produce_units": bool(t.can_produce_units),
                "in_conflict": bool(t.in_conflict),
                "conflict_production": (
                    _res_to_dict(t.conflict_production)
                    if t.conflict_production is not None
                    else None
                ),
                "original_country_id": t.original_country_id,
                "is_sea": bool(t.is_sea),
                "railway_usable": bool(t.railway_usable),
                "conflict_flipped": bool(t.conflict_flipped),
                "production_unit_limit": int(t.production_unit_limit),
                "ports": [_port_to_dict(p) for p in t.ports],
                "port_usable": bool(t.port_usable),
                "convoys": [_convoy_to_dict(cv) for cv in t.convoys],
                "trade_resource": t.trade_resource,
                "pro_allied": bool(t.pro_allied),
                "neutral_garrison": {k: int(v) for k, v in t.neutral_garrison.items()},
                "neutral_invaded": bool(t.neutral_invaded),
                "is_impassable": bool(t.is_impassable),
                "is_capital": bool(t.is_capital),
                "bomb_tokens": int(t.bomb_tokens),
            }
            for tid, t in state.tiles.items()
        },
        "units": [
            {
                "country_id": cid,
                "id": u.id,
                "tile_id": u.tile_id,
                "unit_type": u.unit_type.value,
                "strength": {k: int(v) for k, v in u.strength.items()},
                "used": bool(u.used),
                "is_carrier_air": bool(u.is_carrier_air),
                "dived": bool(u.dived),
            }
            for (cid, _uid), u in state.units.items()
        ],
        "planning_bids": {cid: int(v) for cid, v in state.planning_bids.items()},
        "planning_orders": {cid: list(orders) for cid, orders in state.planning_orders.items()},
        "turn_order_picker_queue": list(state.turn_order_picker_queue),
        "turn_order": list(state.turn_order),
        "railways": {tid: list(dests) for tid, dests in state.railways.items()},
        "movement_log": list(state.movement_log),
        "army_origins": [[cid, uid, *locations] for (cid, uid), locations in state.army_origins.items()],
        "replay_rounds": list(state.replay_rounds),
        "previous_operations": {cid: [dict(op) for op in ops] for cid, ops in state.previous_operations.items()},
        "movement_order_states": {
            cid: list(states) for cid, states in state.movement_order_states.items()
        },
        "movement_turn_index": int(state.movement_turn_index),
        "air_actions": [list(entry) for entry in state.air_actions],
        "carrier_pending_fleets": [[cid, uid] for cid, uid in state.carrier_pending_fleets],
        "round_casualties": {
            cid: {k: int(v) for k, v in cmap.items()}
            for cid, cmap in state.round_casualties.items()
        },
        "round_lost_tile_vp": {cid: int(v) for cid, v in state.round_lost_tile_vp.items()},
        "morale_resolving_penalties": bool(state.morale_resolving_penalties),
        "pending_resource_discard": {
            cid: int(v) for cid, v in state.pending_resource_discard.items()
        },
        "pending_desertions": {cid: int(v) for cid, v in state.pending_desertions.items()},
        "raided_sea_tiles": list(state.raided_sea_tiles),
        "raided_sea_targets": list(state.raided_sea_targets),
        "combat_start_contested_sea_tiles": list(state.combat_start_contested_sea_tiles),
        "completed_sea_raids": list(state.completed_sea_raids),
        "round_traded_countries": list(state.round_traded_countries),
        "phase_confirmations": list(state.phase_confirmations),
        "battle_reports": list(state.battle_reports),
        "casualty_history": state.casualty_history,
        "production_orders": {cid: dict(od) for cid, od in state.production_orders.items()},
        "production_assigning": bool(state.production_assigning),
        "mobilized_infantry": dict(state.mobilized_infantry),
        "production_pool": {
            cid: {k: int(v) for k, v in pmap.items()}
            for cid, pmap in state.production_pool.items()
        },
        "pending_deployments": {
            cid: {
                tid: {k: int(v) for k, v in umap.items()}
                for tid, umap in tmap.items()
            }
            for cid, tmap in state.pending_deployments.items()
        },
        "neutral_choice": dict(state.neutral_choice),
        "pact_active": bool(state.pact_active),
        "pact_broken_by": state.pact_broken_by,
        "pact_broken_round": (
            int(state.pact_broken_round) if state.pact_broken_round is not None else None
        ),
        "round_extra_stress": {cid: int(v) for cid, v in state.round_extra_stress.items()},
        "round_neutral_defense_units": [
            [cid, uid] for cid, uid in state.round_neutral_defense_units
        ],
        "morale_status_reduced_countries": list(state.morale_status_reduced_countries),
        "game_winner": state.game_winner,
        "game_over_reason": state.game_over_reason,
        "combat_sessions": {tid: dict(cs) for tid, cs in state.combat_sessions.items()},
    }

    return {
        "format_version": SAVE_FORMAT_VERSION,
        "match_id": state.match_id,
        "saved_at": saved_at,
        "mode": mode,
        "name": name.strip() if name else "",
        "scenario_id": state.scenario_id,
        "round_number": int(state.round_state.round_number),
        "phase": state.round_state.phase.name,
        "countries": list(state.countries.keys()),
        "state": serialized_state,
    }


def deserialize_match_state(save_data: dict[str, Any]) -> tuple[MatchState, dict[str, Any]]:
    """Restore a MatchState and metadata dict from a serialized save payload."""
    try:
        return _decode_save(save_data)
    except (AttributeError, KeyError, TypeError, IndexError, OverflowError) as exc:
        raise ValueError(f"存档字段缺失或格式错误：{exc}") from exc


def _restore_replay(rows, current_round):
    archive = []
    previous = 0
    for row in rows:
        number = int(row["round"])
        if not previous < number < current_round:
            raise ValueError("回放的回合顺序无效。")
        previous = number
        moves = []
        for move in row["moves"]:
            entry = {"country_id": str(move["country_id"]), "status": str(move["status"])}
            for key in ("unit_id", "from_tile_id", "to_tile_id", "target", "mode"):
                if key in move:
                    entry[key] = str(move[key])
            if "order_index" in move:
                entry["order_index"] = int(move["order_index"])
            moves.append(entry)
        archive.append({
            "round": number, "moves": moves,
            "bids": {cid: int(bid) for cid, bid in row["bids"].items()},
            "order": [str(cid) for cid in row["order"]],
            "stocks": {cid: {k: int(stock[k]) for k in ("oil", "iron", "osr", "stress")}
                       for cid, stock in row["stocks"].items()},
        })
    return tuple(archive)


def _decode_save(save_data: dict[str, Any]) -> tuple[MatchState, dict[str, Any]]:
    if not isinstance(save_data, dict):
        raise ValueError("存档格式无效：必须为 JSON 对象。")
    fmt = save_data.get("format_version")
    if fmt != SAVE_FORMAT_VERSION:
        raise ValueError(f"不支持的存档版本：{fmt!r}。")
    raw = save_data.get("state")
    if not isinstance(raw, dict):
        raise ValueError("存档缺少 state 数据。")
    for key, kind in (("countries", dict), ("tiles", dict), ("units", list), ("turn_order", list)):
        if not isinstance(raw.get(key), kind):
            raise ValueError(f"存档缺少有效的 {key} 数据。")
    if not raw["tiles"] or not raw.get("scenario_id") or save_data.get("scenario_id") != raw["scenario_id"]:
        raise ValueError("存档地块或剧本信息无效。")

    rs_raw = raw.get("round_state")
    if not isinstance(rs_raw, dict):
        raise ValueError("存档缺少 round_state 数据。")
    off_raw = rs_raw.get("officers") or {}
    officers = OfficerAssignments(
        scheduler=str(off_raw.get("scheduler", "local_player")),
        planning=off_raw.get("planning"),
        combat=off_raw.get("combat"),
        economy_morale_production=off_raw.get("economy_morale_production"),
    )
    phase_val = rs_raw["phase"]
    phase = Phase[str(phase_val)] if isinstance(phase_val, str) else Phase(int(phase_val))
    phase_fields = {
        Phase.PLANNING: ("planning_bids", "planning_orders", "turn_order_picker_queue"),
        Phase.MOVEMENT: ("movement_order_states", "movement_turn_index", "planning_orders"),
        Phase.CARRIER_AIRCRAFT: ("carrier_pending_fleets",),
        Phase.COMBAT: ("combat_sessions", "completed_sea_raids"),
        Phase.REFIT_DEPLOY: ("pending_deployments",),
        Phase.MORALE: ("pending_resource_discard", "pending_desertions", "morale_resolving_penalties"),
        Phase.PRODUCTION: ("production_orders", "production_assigning", "production_pool", "pending_deployments"),
    }
    if any(raw.get(key) is None for key in phase_fields.get(phase, ())):
        raise ValueError("存档缺少当前阶段的进度数据。")
    round_state = RoundState(
        officers=officers,
        round_number=int(rs_raw["round_number"]),
        phase=phase,
    )

    countries: dict[str, Country] = {}
    for cid, c_raw in (raw.get("countries") or {}).items():
        countries[str(cid)] = Country(
            player_id=str(c_raw.get("player_id", f"ai_{cid}")),
            status=CountryStatus(str(c_raw.get("status", "start"))),
            income=_res_from_dict(c_raw.get("income", {})),
            unit_ids=[str(u) for u in c_raw.get("unit_ids", [])],
            tile_ids=[str(t) for t in c_raw.get("tile_ids", [])],
            pressure_limit=int(c_raw.get("pressure_limit", 12)),
            stress=int(c_raw.get("stress", 0)),
            reached_red_zone=bool(c_raw.get("reached_red_zone", c_raw.get("status") in (
                CountryStatus.ECONOMIC_COLLAPSE.value, CountryStatus.MASS_DESERTIONS.value
            ))),
            medals=int(c_raw.get("medals", 0)),
            max_planning_orders=int(c_raw.get("max_planning_orders", 9)),
            base_max_orders=int(c_raw.get("base_max_orders", 9)),
            stockpile=_res_from_dict(c_raw.get("stockpile", {})),
            can_gain_oil=bool(c_raw.get("can_gain_oil", True)),
            is_collapsed=bool(c_raw.get("is_collapsed", False)),
        )

    if not countries:
        raise ValueError("存档中没有有效的国家数据。")

    tiles: dict[str, Tile] = {}
    for tid, t_raw in (raw.get("tiles") or {}).items():
        cp_raw = t_raw.get("conflict_production")
        tiles[str(tid)] = Tile(
            id=str(t_raw.get("id", tid)),
            neighbor_ids=[str(n) for n in t_raw.get("neighbor_ids", [])],
            victory_points=int(t_raw.get("victory_points", 0)),
            base_production=_res_from_dict(t_raw.get("base_production", {})),
            can_produce_units=bool(t_raw.get("can_produce_units", False)),
            in_conflict=bool(t_raw.get("in_conflict", False)),
            conflict_production=_res_from_dict(cp_raw) if isinstance(cp_raw, dict) else None,
            original_country_id=(
                str(t_raw["original_country_id"])
                if t_raw.get("original_country_id") is not None
                else None
            ),
            is_sea=bool(t_raw.get("is_sea", False)),
            railway_usable=bool(t_raw.get("railway_usable", True)),
            conflict_flipped=bool(t_raw.get("conflict_flipped", False)),
            production_unit_limit=int(t_raw.get("production_unit_limit", 0)),
            ports=tuple(_port_from_dict(p) for p in t_raw.get("ports", [])),
            port_usable=bool(t_raw.get("port_usable", True)),
            convoys=tuple(_convoy_from_dict(cv) for cv in t_raw.get("convoys", [])),
            trade_resource=(
                str(t_raw["trade_resource"])
                if t_raw.get("trade_resource") is not None
                else None
            ),
            pro_allied=bool(t_raw.get("pro_allied", False)),
            neutral_garrison={
                str(k): int(v) for k, v in (t_raw.get("neutral_garrison") or {}).items()
            },
            neutral_invaded=bool(t_raw.get("neutral_invaded", False)),
            is_impassable=bool(t_raw.get("is_impassable", False)),
            is_capital=bool(t_raw.get("is_capital", False)),
            bomb_tokens=int(t_raw.get("bomb_tokens", 0)),
        )

    # Older saves embed the board from before the Pacific adjacency corrections.
    if raw["scenario_id"] in ("war_in_the_pacific", "global_war"):
        for a, b in (("J5", "J6"), ("P-13", "P-17"), ("P-4", "P-9")):
            if a in tiles and b in tiles:
                for src, dst in ((a, b), (b, a)):
                    neighbors = tiles[src].neighbor_ids
                    if dst not in neighbors:
                        neighbors.append(dst)
                        neighbors.sort()

    raw_railways = raw.get("railways") or {}
    if not isinstance(raw_railways, dict) or any(
        not isinstance(dests, (list, tuple)) for dests in raw_railways.values()
    ):
        raise ValueError("存档铁路数据无效。")
    railways = {str(tid): tuple(str(d) for d in dests) for tid, dests in raw_railways.items()}
    if raw["scenario_id"] in ("global_war", "war_in_the_pacific", "war_in_europe", "eastern_front"):
        data = get_data_dir()
        current = _load_railways(data / "railways.json", set(tiles))
        for tid in ("J5", "J6", "J7", "J8", "J9"):
            if tid in current:
                railways[tid] = current[tid]
        for port in _read_config(data / "ports.json")["ports"]:
            tile = tiles.get(port["land_tile"])
            sea = port["sea_tile"]
            if tile and sea in tiles and not any(p.sea_tile == sea for p in tile.ports):
                tile.ports += (Port(sea, _res_from_dict(port["resources"])),)

    units: dict[tuple[str, str], Unit] = {}
    for u_raw in raw.get("units") or []:
        cid = str(u_raw["country_id"])
        uid = str(u_raw["id"])
        if (cid, uid) in units or cid not in countries or u_raw["tile_id"] not in tiles:
            raise ValueError(f"存档单位 {cid}/{uid} 重复或所属国家、地块不存在。")
        units[(cid, uid)] = Unit(
            id=uid,
            tile_id=str(u_raw["tile_id"]),
            unit_type=UnitType(str(u_raw["unit_type"])),
            strength={str(k): int(v) for k, v in (u_raw.get("strength") or {}).items()},
            used=bool(u_raw.get("used", False)),
            is_carrier_air=bool(u_raw.get("is_carrier_air", False)),
            dived=bool(u_raw.get("dived", False)),
        )

    match_id = save_data.get("match_id")
    previous = raw.get("previous_operations", {})
    origins = {}
    records = raw.get("army_origins", [])
    if not isinstance(records, list):
        raise ValueError("Invalid army origins")
    for record in records:
        if not isinstance(record, list) or len(record) not in (3, 4) or not all(isinstance(v, str) for v in record):
            raise ValueError("Invalid army position record")
        cid, uid, *positions = record
        if cid not in countries or any(t not in tiles or tiles[t].is_sea for t in positions):
            raise ValueError("Invalid army position")
        origins[cid, uid] = tuple(positions)
    if not isinstance(previous, dict):
        raise ValueError("Invalid previous operations")
    if match_id is not None and (not isinstance(match_id, str) or not match_id.strip()):
        raise ValueError("存档对局编号无效。")
    raw_neutral = raw.get("neutral_choice")
    if raw_neutral is not None and not isinstance(raw_neutral, dict):
        raise ValueError("存档中立国指挥选择无效。")
    state = MatchState(
        match_id=match_id or uuid4().hex,
        version=int(raw.get("version", 1)),
        scenario_id=str(raw.get("scenario_id", save_data.get("scenario_id", "eastern_front"))),
        round_state=round_state,
        countries=countries,
        tiles=tiles,
        units=units,
        planning_bids={
            str(cid): int(v) for cid, v in (raw.get("planning_bids") or {}).items()
        },
        planning_orders={
            str(cid): list(orders) for cid, orders in (raw.get("planning_orders") or {}).items()
        },
        turn_order_picker_queue=tuple(str(x) for x in (raw.get("turn_order_picker_queue") or ())),
        turn_order=tuple(
            (str(x) if x is not None else None) for x in (raw.get("turn_order") or ())
        ),
        railways=railways,
        movement_log=tuple(dict(x) for x in (raw.get("movement_log") or ())),
        army_origins=origins,
        replay_rounds=_restore_replay(raw.get("replay_rounds", []), round_state.round_number),
        previous_operations={
            cid: [{"target": op["target"], "result": op["result"]} for op in ops[:9]
                  if isinstance(op, dict) and isinstance(op.get("target"), str)
                  and op["target"] in tiles and op.get("result") in ("moved", "skipped", "invalid")]
            for cid, ops in previous.items()
            if cid in countries and isinstance(ops, list)
        },
        movement_order_states={
            str(cid): tuple(str(s) for s in states)
            for cid, states in (raw.get("movement_order_states") or {}).items()
        },
        movement_turn_index=int(raw.get("movement_turn_index", 0)),
        air_actions=tuple((str(cid), str(uid), str(origin)) for cid, uid, origin in raw.get("air_actions", [])),
        carrier_pending_fleets=tuple(
            (str(pair[0]), str(pair[1]))
            for pair in (raw.get("carrier_pending_fleets") or ())
        ),
        round_casualties={
            str(cid): {str(k): int(v) for k, v in cmap.items()}
            for cid, cmap in (raw.get("round_casualties") or {}).items()
        },
        round_lost_tile_vp={
            str(cid): int(v) for cid, v in (raw.get("round_lost_tile_vp") or {}).items()
        },
        morale_resolving_penalties=bool(raw.get("morale_resolving_penalties", False)),
        pending_resource_discard={
            str(cid): int(v) for cid, v in (raw.get("pending_resource_discard") or {}).items()
        },
        pending_desertions={
            str(cid): int(v) for cid, v in (raw.get("pending_desertions") or {}).items()
        },
        raided_sea_tiles=tuple(str(x) for x in (raw.get("raided_sea_tiles") or ())),
        raided_sea_targets=tuple(str(x) for x in (raw.get("raided_sea_targets") or ())),
        combat_start_contested_sea_tiles=tuple(
            str(x) for x in (raw.get("combat_start_contested_sea_tiles") or ())
        ),
        completed_sea_raids=tuple(dict(x) for x in (raw.get("completed_sea_raids") or ())),
        round_traded_countries=tuple(str(x) for x in (raw.get("round_traded_countries") or ())),
        phase_confirmations=tuple(str(x) for x in (raw.get("phase_confirmations") or ())),
        battle_reports=tuple(dict(x) for x in (raw.get("battle_reports") or ())),
        casualty_history={
            str(int(number)): {side: int(totals[side]) for side in ("axis", "allies")}
            for number, totals in raw.get("casualty_history", {}).items()
        },
        production_orders={
            str(cid): dict(od) for cid, od in (raw.get("production_orders") or {}).items()
        },
        production_assigning=bool(raw.get("production_assigning", False)),
        mobilized_infantry=dict(raw.get("mobilized_infantry", {})),
        production_pool={
            str(cid): {str(k): int(v) for k, v in pmap.items()}
            for cid, pmap in (raw.get("production_pool") or {}).items()
        },
        pending_deployments={
            str(cid): {
                str(tid): {str(k): int(v) for k, v in umap.items()}
                for tid, umap in tmap.items()
            }
            for cid, tmap in (raw.get("pending_deployments") or {}).items()
        },
        neutral_choice=dict(raw_neutral or {}),
        pact_active=bool(raw.get("pact_active", False)),
        pact_broken_by=(
            str(raw["pact_broken_by"]) if raw.get("pact_broken_by") is not None else None
        ),
        pact_broken_round=(
            int(raw["pact_broken_round"]) if raw.get("pact_broken_round") is not None else None
        ),
        round_extra_stress={
            str(cid): int(v) for cid, v in (raw.get("round_extra_stress") or {}).items()
        },
        round_neutral_defense_units=tuple(
            (str(pair[0]), str(pair[1]))
            for pair in (raw.get("round_neutral_defense_units") or ())
        ),
        morale_status_reduced_countries=tuple(
            str(x) for x in (raw.get("morale_status_reduced_countries") or ())
        ),
        game_winner=str(raw["game_winner"]) if raw.get("game_winner") is not None else None,
        game_over_reason=str(raw.get("game_over_reason", "")),
        combat_sessions={
            str(tid): dict(cs) for tid, cs in (raw.get("combat_sessions") or {}).items()
        },
    )

    _validate_state(state)
    for tid, session in state.combat_sessions.items():
        if session.get("controller_candidates") or session.get("allocation_participants"):
            # Rebuild the choices from combat results, including for territory-only legacy saves.
            # Do not ask players to confirm repairs again or commit a result while loading.
            clean = dict(session)
            for key in ("controller_candidates", "allocation_participants", "medal_candidates", "medal_count"):
                clean.pop(key, None)
            preview = GameEngine(replace(state, combat_sessions={tid: clean})).combat_finalize(tid)
            if tid not in preview.combat_sessions:
                raise ValueError("存档中的战后分配与战斗结果不符。")
            state.combat_sessions[tid] = preview.combat_sessions[tid]
    meta = {
        "name": str(save_data.get("name", "")),
        "saved_at": str(save_data.get("saved_at", "")),
        "mode": str(save_data.get("mode", "solo")),
        "scenario_id": state.scenario_id,
        "round_number": int(state.round_state.round_number),
        "phase": state.round_state.phase.name,
    }
    return state, meta


def _validate_state(state: MatchState) -> None:
    countries = set(state.countries)
    phase = state.round_state.phase
    if state.round_state.round_number < 1 or any(t.id != tid for tid, t in state.tiles.items()):
        raise ValueError("存档轮次或地块编号无效。")
    claimed = set()
    recorded_air = set()
    unavailable_fleets = set(state.carrier_pending_fleets)
    for cid, uid, origin in state.air_actions:
        air = state.units.get((cid, uid))
        if air is None or air.unit_type != UnitType.AIR_FORCE or (cid, uid) in recorded_air:
            raise ValueError("存档空军撤回记录无效。")
        recorded_air.add((cid, uid))
        if phase == Phase.CARRIER_AIRCRAFT:
            fleet = state.units.get((cid, origin))
            if (not air.is_carrier_air or fleet is None or not fleet.strength.get("CV")
                    or (cid, origin) in unavailable_fleets):
                raise ValueError("存档舰载机派遣记录无效。")
            unavailable_fleets.add((cid, origin))
        elif phase != Phase.REFIT_DEPLOY or air.used or air.is_carrier_air or origin not in state.tiles:
            raise ValueError("存档空军着陆记录无效。")
    for tid, uid in state.mobilized_infantry.items():
        unit = state.units.get(("CHN", uid))
        if (phase != Phase.PRODUCTION or not state.production_assigning or unit is None
                or unit.tile_id != tid or set(unit.strength) != {"inf"}):
            raise ValueError("存档中国动员部队数据不一致。")
    for tid, tile in state.tiles.items():
        if tile.original_country_id is not None and tile.original_country_id not in countries:
            raise ValueError(f"存档地块 {tid} 的原始所属国家不存在。")
    for cid, country in state.countries.items():
        ids = {uid for owner, uid in state.units if owner == cid}
        if len(country.unit_ids) != len(ids) or set(country.unit_ids) != ids:
            raise ValueError(f"存档国家 {cid} 的部队清单与单位数据不符。")
        for tid in country.tile_ids:
            if tid not in state.tiles or state.tiles[tid].is_sea or tid in claimed:
                raise ValueError(f"存档领土 {tid} 缺失或重复归属。")
            claimed.add(tid)
    for mapping in (state.planning_orders, state.planning_bids, state.movement_order_states,
                    state.production_orders, state.production_pool, state.pending_deployments,
                    state.phase_confirmations, state.pending_desertions, state.pending_resource_discard):
        if not countries.issuperset(mapping):
            raise ValueError("存档阶段数据引用了不存在的国家。")
    slots = [cid for cid in state.turn_order if cid is not None]
    queue = state.turn_order_picker_queue
    participants = slots + list(queue)
    if (len(state.turn_order) != len(countries) or len(set(participants)) != len(participants)
            or ((participants or phase > Phase.PLANNING) and set(participants) != countries)
            or (queue and phase != Phase.PLANNING)):
        raise ValueError("存档行动顺序或选位队列无效。")
    if phase == Phase.PLANNING:
        if (not set(state.planning_orders).issuperset(state.planning_bids)
                or bool(queue) != (set(state.planning_bids) == countries) or (slots and not queue)):
            raise ValueError("存档战略指令、出价和选位状态不一致。")
    if phase == Phase.MOVEMENT:
        index = state.movement_turn_index
        if (not 0 <= index < len(slots)
                or "pending" not in state.movement_order_states.get(slots[index], ())
                or any(len(state.movement_order_states.get(cid, ())) != len(state.planning_orders.get(cid, ()))
                       for cid in countries)):
            raise ValueError("存档移动进度无效。")
    choice = state.neutral_choice
    if choice:
        idx = choice.get("order_index")
        options = choice.get("options")
        invader = choice.get("invader")
        if (phase != Phase.MOVEMENT or invader != slots[state.movement_turn_index]
                or type(idx) is not int or not 0 <= idx < len(state.planning_orders[invader])
                or state.movement_order_states[invader][idx] != "pending"
                or not isinstance(options, list) or not options
                or not all(isinstance(c, str) for c in options) or not countries.issuperset(options)
                or choice.get("actor") != options[0] or choice.get("tile_id") not in state.tiles
                or any(key not in choice or (choice[key] is not None and not isinstance(choice[key], dict))
                       for key in ("leave_strength", "leave_by_tile"))):
            raise ValueError("存档中立国指挥选择无效。")
    if any(not isinstance(order, dict) for orders in state.planning_orders.values() for order in orders):
        raise ValueError("存档战略指令格式无效。")
    if any(key not in state.units for key in state.carrier_pending_fleets):
        raise ValueError("存档待操作舰队不存在。")
    if phase == Phase.PRODUCTION and not state.production_assigning:
        if not set(state.production_orders).issuperset(state.phase_confirmations):
            raise ValueError("存档缺少已确认的生产订单。")
    if any(tid not in state.tiles for tid in state.combat_sessions) or any(
        tid not in state.tiles for deps in state.pending_deployments.values() for tid in deps
    ):
        raise ValueError("存档战斗或部署地块不存在。")


def remap_state_players(
    state: MatchState,
    country_to_player: dict[str, str],
    scheduler_player_id: str,
) -> MatchState:
    """Return a MatchState with updated country player ownership and scheduler officer."""
    updated_countries = {
        cid: replace(country, player_id=country_to_player.get(cid, f"ai_{cid}"))
        for cid, country in state.countries.items()
    }
    updated_round = replace(
        state.round_state,
        officers=OfficerAssignments(scheduler=scheduler_player_id),
    )
    return replace(
        state,
        round_state=updated_round,
        countries=updated_countries,
    )
