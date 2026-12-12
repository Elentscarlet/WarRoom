from collections.abc import Mapping
from dataclasses import replace
from itertools import groupby
from pathlib import Path
from random import choice, shuffle

from ..scenarios import DEFAULT_SCENARIO, load_setup
from .combat_session import (
    assign_combat_hit as _assign_combat_hit,
    confirm_combat_session as _confirm_combat_session,
    open_combat_session as _open_combat_session,
    repair_combat_unit as _repair_combat_unit,
    roll_or_advance_combat as _roll_or_advance_combat,
    set_combat_stances as _set_combat_stances,
    tally_surviving_units as _tally_surviving_units,
)
from .economy import settle_economy as _settle_economy
from .models import CountryStatus, Resources, UnitType
from .movement import (
    activate_neutral_if_invaded as _activate_neutral_if_invaded,
    are_enemies as _are_enemies,
    dispatch_carrier_aircraft as _dispatch_carrier_aircraft,
    execute_movement_order as _execute_movement_order,
    finish_carrier_phase as _finish_carrier_phase,
    next_active_movement_index as _next_active_movement_index,
    pending_carrier_fleets as _pending_carrier_fleets,
    resolve_movement as _resolve_movement,
    skip_movement_order as _skip_movement_order,
    update_conflict_markers as _update_conflict_markers,
)
from .phases import OfficerAssignments, Phase
from .morale import (
    apply_morale_pressures as _apply_morale_pressures,
    apply_status_penalties as _apply_status_penalties,
    check_collapsed_nations as _check_collapsed_nations,
    check_victory as _check_victory,
    desert_morale_troop as _desert_morale_troop,
    discard_morale_resources as _discard_morale_resources,
    resolve_morale as _resolve_morale,
    spend_medal_reduce_stress as _spend_medal_reduce_stress,
    spend_medals_reduce_status as _spend_medals_reduce_status,
)
from .production import (
    apply_production_orders as _apply_production_orders,
    assign_production_unit as _assign_production_unit,
    execute_trade as _execute_trade,
    unassign_production_unit as _unassign_production_unit,
    validate_production_order as _validate_production_order,
)
from .refit import (
    deploy_add_to_unit as _deploy_add_to_unit,
    deploy_create_unit as _deploy_create_unit,
    eliminate_stranded_air_units as _eliminate_stranded_air_units,
    finish_refit_phase as _finish_refit_phase,
    land_air_unit as _land_air_unit,
    merge_units as _merge_units,
    split_unit as _split_unit,
)
from .state import MatchState


class GameEngine:
    """Authoritative single-match state machine."""

    def __init__(self, state: MatchState) -> None:
        self._state = state

    @property
    def state(self) -> MatchState:
        return self._state

    @classmethod
    def from_scenario(
        cls,
        players: Mapping[str, str],
        officers: OfficerAssignments,
        *,
        scenario_path: Path = DEFAULT_SCENARIO,
    ) -> "GameEngine":
        setup = load_setup(players, officers, scenario_path=scenario_path)
        state = MatchState(
            version=1,
            scenario_id=setup.scenario_id,
            round_state=setup.round_state,
            countries=setup.countries,
            tiles=setup.tiles,
            units=setup.units,
            turn_order=tuple(None for _ in setup.countries),
            railways=setup.railways,
            pact_active=("SOV" in setup.countries and "JPN" in setup.countries),
        )
        return cls(state)

    def settle_economy(self, player_id: str, *, expected_round: int) -> MatchState:
        result = _settle_economy(
            self._state.round_state,
            self._state.countries,
            self._state.tiles,
            player_id,
            expected_round=expected_round,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=result.round_state,
            countries=result.countries,
            planning_bids={},
            planning_orders={},
            turn_order_picker_queue=(),
            turn_order=tuple(None for _ in result.countries),
            movement_log=(),
            movement_order_states={},
            movement_turn_index=0,
            carrier_pending_fleets=(),
        )
        return self._state

    def set_railway_usable(self, tile_id: str, usable: bool) -> MatchState:
        if tile_id not in self._state.tiles:
            raise ValueError(f"Unknown tile {tile_id!r}.")
        tiles = dict(self._state.tiles)
        tiles[tile_id] = replace(tiles[tile_id], railway_usable=bool(usable))
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            tiles=tiles,
        )
        return self._state

    def resolve_movement(self, player_id: str, *, expected_round: int) -> MatchState:
        result = _resolve_movement(
            self._state.round_state,
            self._state.countries,
            self._state.tiles,
            self._state.units,
            self._state.railways,
            self._state.turn_order,
            self._state.planning_orders,
            player_id,
            expected_round=expected_round,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=result.round_state,
            countries=result.countries,
            tiles=result.tiles,
            units=result.units,
            movement_log=result.movement_log,
            movement_turn_index=len(self._state.turn_order),
            carrier_pending_fleets=(
                _pending_carrier_fleets(result.units)
                if result.round_state.phase == Phase.CARRIER_AIRCRAFT
                else ()
            ),
        )
        return self._state

    def execute_movement_order(
        self, player_id: str, country_id: str, order_index: int
    ) -> MatchState:
        order_states = self._state.movement_order_states
        if not order_states:
            order_states = {
                cid: tuple("pending" for _ in self._state.planning_orders.get(cid, []))
                for cid in self._state.countries
            }
        (
            next_round_state,
            updated_countries,
            updated_units,
            new_order_states,
            next_index,
            entry,
        ) = _execute_movement_order(
            self._state.round_state,
            self._state.countries,
            self._state.tiles,
            self._state.units,
            self._state.railways,
            self._state.turn_order,
            self._state.planning_orders,
            order_states,
            self._state.movement_turn_index,
            country_id,
            order_index,
            player_id,
            pact_active=self._state.pact_active,
            scenario_id=self._state.scenario_id,
        )
        next_tiles = dict(self._state.tiles)
        next_extra_stress = dict(self._state.round_extra_stress)
        next_neutral_def = list(self._state.round_neutral_defense_units)
        if entry.get("status") in ("moved", "pinned_stopped") and entry.get("to_tile_id"):
            moved_unit = updated_units.get((country_id, str(entry.get("unit_id", ""))))
            if moved_unit is not None:
                invaded, spawned = _activate_neutral_if_invaded(
                    str(entry["to_tile_id"]),
                    country_id,
                    moved_unit.unit_type,
                    updated_countries,
                    next_tiles,
                    updated_units,
                    self._state.turn_order,
                )
                if invaded:
                    next_extra_stress[country_id] = next_extra_stress.get(country_id, 0) + 1
                    next_neutral_def.extend(spawned)

        next_pending_carrier = self._state.carrier_pending_fleets
        next_confs = self._state.phase_confirmations
        if next_round_state.phase == Phase.CARRIER_AIRCRAFT:
            next_pending_carrier = _pending_carrier_fleets(updated_units)
            if not next_pending_carrier:
                next_round_state = next_round_state.advance(
                    player_id,
                    expected_round=next_round_state.round_number,
                    expected_phase=Phase.CARRIER_AIRCRAFT,
                )
            else:
                next_confs = self._auto_carrier_confirmations(next_round_state.phase, next_pending_carrier)
        if next_round_state.phase == Phase.COMBAT:
            next_tiles = _update_conflict_markers(
                next_tiles, updated_units, updated_countries, pact_active=self._state.pact_active
            )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=next_round_state,
            countries=updated_countries,
            tiles=next_tiles,
            units=updated_units,
            movement_order_states=new_order_states,
            movement_turn_index=next_index,
            movement_log=(*self._state.movement_log, entry),
            carrier_pending_fleets=next_pending_carrier,
            phase_confirmations=next_confs,
            round_extra_stress=next_extra_stress,
            round_neutral_defense_units=tuple(next_neutral_def),
        )
        return self._state

    def deduct_country_resources(
        self, country_id: str, deltas: Mapping[str, int]
    ) -> MatchState:
        country = self._state.countries.get(country_id)
        if country is None:
            raise ValueError(f"Unknown country {country_id!r}.")
        sp = country.stockpile
        next_stockpile = Resources(
            oil=max(0, sp.oil - max(0, int(deltas.get("oil", 0)))),
            iron=max(0, sp.iron - max(0, int(deltas.get("iron", 0)))),
            osr=max(0, sp.osr - max(0, int(deltas.get("osr", 0)))),
        )
        next_countries = dict(self._state.countries)
        next_countries[country_id] = replace(country, stockpile=next_stockpile)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
        )
        return self._state

    def destroy_tile_infrastructure(self, tile_id: str) -> MatchState:
        tile = self._state.tiles.get(tile_id)
        if tile is None:
            raise ValueError(f"Unknown tile {tile_id!r}.")
        next_tiles = dict(self._state.tiles)
        next_tiles[tile_id] = replace(tile, railway_usable=False, port_usable=False)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            tiles=next_tiles,
        )
        return self._state

    def destroy_pending_deployment(
        self, country_id: str, tile_id: str, troop: str = ""
    ) -> MatchState:
        next_deps = {
            cid: {tid: dict(u_d) for tid, u_d in t_map.items()}
            for cid, t_map in self._state.pending_deployments.items()
        }
        c_deps = next_deps.get(country_id, {})
        t_deps = c_deps.get(tile_id, {})
        if not t_deps:
            return self._state
        target_troop = troop if (troop and t_deps.get(troop, 0) > 0) else next((k for k, v in t_deps.items() if v > 0), "")
        if target_troop:
            t_deps[target_troop] -= 1
            if t_deps[target_troop] <= 0:
                t_deps.pop(target_troop, None)
            if not t_deps:
                c_deps.pop(tile_id, None)
            if not c_deps:
                next_deps.pop(country_id, None)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            pending_deployments=next_deps,
        )
        return self._state

    def _sweep_unguarded_transports(
        self,
        sea_tile_id: str,
        next_units: dict[tuple[str, str], object],
        next_countries: dict[str, object],
        next_casualties: dict[str, dict[str, int]],
    ) -> None:
        pact = self._state.pact_active
        on_tile = [
            (key, u)
            for key, u in next_units.items()
            if u.tile_id == sea_tile_id and sum(u.strength.values()) > 0
        ]
        transports = [(key, u) for key, u in on_tile if u.unit_type == UnitType.ARMY]
        if not transports:
            return
        for (cid, uid), u in transports:
            has_enemy_air = any(
                ou.unit_type == UnitType.AIR_FORCE and _are_enemies(cid, ocid, pact_active=pact)
                for (ocid, _), ou in on_tile
            )
            has_enemy_navy = any(
                ou.unit_type == UnitType.NAVY and _are_enemies(cid, ocid, pact_active=pact)
                for (ocid, _), ou in on_tile
            )
            if not has_enemy_air and not has_enemy_navy:
                continue
            has_non_sub_guard = any(
                (
                    ou.unit_type == UnitType.AIR_FORCE
                    or (
                        ou.unit_type == UnitType.NAVY
                        and (
                            ou.strength.get("BB", 0) > 0
                            or ou.strength.get("CV", 0) > 0
                            or ou.strength.get("CR", 0) > 0
                        )
                    )
                )
                and not _are_enemies(cid, ocid, pact_active=pact)
                for (ocid, _), ou in on_tile
            )
            has_sub_guard = any(
                ou.unit_type == UnitType.NAVY
                and ou.strength.get("SS", 0) > 0
                and not _are_enemies(cid, ocid, pact_active=pact)
                for (ocid, _), ou in on_tile
            )
            guarded = has_non_sub_guard or (has_sub_guard and not has_enemy_air)
            if not guarded:
                c_cas = next_casualties.setdefault(cid, {})
                for troop, cnt in u.strength.items():
                    if cnt > 0:
                        c_cas[troop] = c_cas.get(troop, 0) + cnt
                next_units.pop((cid, uid), None)
                c_obj = next_countries.get(cid)
                if c_obj is not None:
                    next_countries[cid] = replace(
                        c_obj,
                        unit_ids=[x for x in c_obj.unit_ids if x != uid],
                    )

    def resolve_tile_battle(
        self, tile_id: str, surviving_units: list[dict]
    ) -> MatchState:
        tile = self._state.tiles.get(tile_id)
        if tile is None:
            raise ValueError(f"Unknown tile {tile_id!r}.")

        surviving_map: dict[tuple[str, str], dict[str, int]] = {}
        for entry in surviving_units:
            cid = str(entry.get("country_id", ""))
            uid = str(entry.get("unit_id", ""))
            raw_str = entry.get("strength", {})
            if cid and uid and isinstance(raw_str, Mapping):
                cleaned = {
                    str(k): int(v)
                    for k, v in raw_str.items()
                    if int(v) > 0
                }
                surviving_map[(cid, uid)] = cleaned

        neutral_def_set = set(self._state.round_neutral_defense_units)
        next_units = {}
        removed_by_country: dict[str, set[str]] = {}
        next_casualties = {
            cid: dict(c_map) for cid, c_map in self._state.round_casualties.items()
        }
        for key, unit in self._state.units.items():
            cid, uid = key
            if unit.tile_id != tile_id or (tile.is_sea and unit.unit_type == UnitType.ARMY):
                next_units[key] = unit
                continue
            new_strength = surviving_map.get(key, {})
            if key not in neutral_def_set:
                for troop, old_cnt in unit.strength.items():
                    lost = max(0, int(old_cnt) - int(new_strength.get(troop, 0)))
                    if lost > 0:
                        c_cas = next_casualties.setdefault(cid, {})
                        c_cas[troop] = c_cas.get(troop, 0) + lost
            if sum(new_strength.values()) > 0:
                next_units[key] = replace(
                    unit,
                    strength=new_strength,
                    used=(True if unit.unit_type == UnitType.AIR_FORCE else unit.used),
                )
            else:
                removed_by_country.setdefault(cid, set()).add(uid)

        next_countries = dict(self._state.countries)
        for cid, removed_ids in removed_by_country.items():
            country = next_countries.get(cid)
            if country is not None:
                next_countries[cid] = replace(
                    country,
                    unit_ids=[u for u in country.unit_ids if u not in removed_ids],
                )

        if tile.is_sea:
            self._sweep_unguarded_transports(
                tile_id, next_units, next_countries, next_casualties
            )

        present = list({
            cid
            for (cid, _), u in next_units.items()
            if u.tile_id == tile_id and sum(u.strength.values()) > 0
        })
        has_conflict = any(
            _are_enemies(present[i], present[j], pact_active=self._state.pact_active)
            for i in range(len(present))
            for j in range(i + 1, len(present))
        )
        army_present = list({
            cid
            for (cid, _), u in next_units.items()
            if u.tile_id == tile_id
            and u.unit_type == UnitType.ARMY
            and sum(u.strength.values()) > 0
        })
        next_lost_vp = dict(self._state.round_lost_tile_vp)
        next_deps = {
            cid: {tid: dict(u_d) for tid, u_d in t_map.items()}
            for cid, t_map in self._state.pending_deployments.items()
        }
        next_pact_active = self._state.pact_active
        if not tile.is_sea and not has_conflict and army_present:
            current_owner = next(
                (cid for cid, c in next_countries.items() if tile_id in c.tile_ids),
                None,
            )
            if current_owner not in army_present:
                orig_cid = tile.original_country_id
                orig_obj = next_countries.get(orig_cid) if orig_cid else None
                can_restore_orig = (
                    orig_cid is not None
                    and orig_obj is not None
                    and not orig_obj.is_collapsed
                    and orig_obj.status != CountryStatus.MASS_DESERTIONS
                    and not _are_enemies(orig_cid, army_present[0])
                )
                if can_restore_orig:
                    new_owner = orig_cid
                elif orig_cid in army_present:
                    new_owner = orig_cid
                else:
                    new_owner = army_present[0]

                for cid, country in list(next_countries.items()):
                    if cid != new_owner and tile_id in country.tile_ids:
                        next_countries[cid] = replace(
                            country,
                            tile_ids=[t for t in country.tile_ids if t != tile_id],
                        )
                # Capture pending units under construction on this tile (China cannot capture Air/Naval)
                captured_deps: dict[str, int] = {}
                for cid in list(next_deps.keys()):
                    if cid != new_owner and tile_id in next_deps[cid]:
                        c_tdeps = next_deps[cid].pop(tile_id, {})
                        for tr, cnt in c_tdeps.items():
                            if new_owner == "CHN" and tr in ("ftr", "bmr", "BB", "CV", "CR", "SS"):
                                continue
                            captured_deps[tr] = captured_deps.get(tr, 0) + cnt
                if captured_deps:
                    owner_deps = next_deps.setdefault(new_owner, {})
                    t_d = owner_deps.setdefault(tile_id, {})
                    for tr, cnt in captured_deps.items():
                        t_d[tr] = t_d.get(tr, 0) + cnt

                is_neutral_tile = tile_id.startswith("N") or current_owner is None
                pact_no_medal = (
                    self._state.pact_broken_round == self._state.round_state.round_number
                    and new_owner == self._state.pact_broken_by
                    and current_owner in ("SOV", "JPN")
                )
                medal_gain = 0 if (is_neutral_tile or pact_no_medal) else (3 if tile.is_capital else 1)

                owner_obj = next_countries.get(new_owner)
                if owner_obj is not None and tile_id not in owner_obj.tile_ids:
                    next_countries[new_owner] = replace(
                        owner_obj,
                        tile_ids=[*owner_obj.tile_ids, tile_id],
                        medals=owner_obj.medals + medal_gain,
                    )
                if current_owner is not None and tile.victory_points > 0:
                    next_lost_vp[current_owner] = next_lost_vp.get(current_owner, 0) + tile.victory_points
                if tile_id in ("R1", "G1"):
                    next_pact_active = False

        next_tiles = dict(self._state.tiles)
        next_tiles[tile_id] = replace(
            tile,
            in_conflict=has_conflict,
            conflict_flipped=has_conflict,
        )

        winner, win_reason = _check_victory(
            self._state.scenario_id, next_countries, next_units
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            tiles=next_tiles,
            units=next_units,
            pending_deployments=next_deps,
            round_casualties=next_casualties,
            round_lost_tile_vp=next_lost_vp,
            pact_active=next_pact_active,
            game_winner=winner or self._state.game_winner,
            game_over_reason=win_reason or self._state.game_over_reason,
        )
        return self._state

    def append_battle_report(self, report: dict) -> MatchState:
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            battle_reports=(*self._state.battle_reports, dict(report)),
        )
        return self._state

    def execute_sea_raid(self, sea_tile_id: str) -> MatchState:
        if self._state.round_state.phase != Phase.COMBAT:
            raise ValueError("Sea raids can only be executed during COMBAT phase.")
        pending = self._state._compute_pending_sea_raids()
        raid = next((r for r in pending if r["sea_tile_id"] == sea_tile_id), None)
        if raid is None:
            raise ValueError(f"No pending sea raid on {sea_tile_id!r}.")

        faces = (
            ["yellow"] * 4
            + ["blue"] * 3
            + ["green"] * 2
            + ["red"]
            + ["white"]
            + ["black"]
        )
        rolled = {"yellow": 0, "blue": 0, "green": 0, "red": 0, "white": 0, "black": 0}
        for _ in range(int(raid["dice_count"])):
            rolled[choice(faces)] += 1

        rem_oil = rolled["red"]
        rem_iron = rolled["blue"]
        rem_osr = rolled["yellow"]
        next_countries = dict(self._state.countries)
        losses_by_owner: dict[str, dict[str, int]] = {}

        for tgt in raid["targets"]:
            owner = str(tgt["owner"])
            res = tgt["resources"]
            country = next_countries.get(owner)
            if country is None:
                continue
            sp = country.stockpile
            loss_oil = min(rem_oil, int(res["oil"]), sp.oil)
            loss_iron = min(rem_iron, int(res["iron"]), sp.iron)
            loss_osr = min(rem_osr, int(res["osr"]), sp.osr)
            rem_oil -= loss_oil
            rem_iron -= loss_iron
            rem_osr -= loss_osr
            if loss_oil + loss_iron + loss_osr > 0:
                next_countries[owner] = replace(
                    country,
                    stockpile=Resources(
                        oil=sp.oil - loss_oil,
                        iron=sp.iron - loss_iron,
                        osr=sp.osr - loss_osr,
                    ),
                )
                lo = losses_by_owner.setdefault(owner, {"oil": 0, "iron": 0, "osr": 0})
                lo["oil"] += loss_oil
                lo["iron"] += loss_iron
                lo["osr"] += loss_osr

        roll_str = " ".join(
            f"{lbl}{rolled[c]}"
            for c, lbl in (("yellow", "黄"), ("blue", "蓝"), ("green", "绿"), ("red", "红"), ("white", "白"), ("black", "黑"))
            if rolled[c] > 0
        ) or "无"
        loss_parts = [
            f"{cid}[-{d['oil']}油 -{d['iron']}钢 -{d['osr']}民]"
            for cid, d in losses_by_owner.items()
        ]
        summary = f"投 {raid['dice_count']} 骰 [{roll_str}] → " + ("，".join(loss_parts) if loss_parts else "无资源损失")
        report = {"tile_id": sea_tile_id, "stage": "袭击", "summary": summary}
        total_losses = {
            "oil": sum(d["oil"] for d in losses_by_owner.values()),
            "iron": sum(d["iron"] for d in losses_by_owner.values()),
            "osr": sum(d["osr"] for d in losses_by_owner.values()),
        }
        completed_entry = {
            "sea_tile_id": sea_tile_id,
            "raider_countries": list(raid.get("raider_countries", [])),
            "target_countries": list(raid.get("target_countries", [])),
            "dice_count": int(raid["dice_count"]),
            "targets": list(raid["targets"]),
            "losses_by_owner": losses_by_owner,
            "total_losses": total_losses,
        }

        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            raided_sea_tiles=(*self._state.raided_sea_tiles, sea_tile_id),
            completed_sea_raids=(*self._state.completed_sea_raids, completed_entry),
            battle_reports=(*self._state.battle_reports, report),
        )
        return self._state

    def finish_combat_phase(
        self, player_id: str, country_id: str | None = None
    ) -> MatchState:
        if self._state.round_state.phase != Phase.COMBAT:
            raise ValueError("Not in COMBAT phase.")
        if any(t.in_conflict and not t.conflict_flipped for t in self._state.tiles.values()):
            raise ValueError("Resolve all active conflicts before entering Refit & Deploy.")
        if self._state._compute_pending_sea_raids():
            raise ValueError("Execute all pending port/convoy raids before entering Refit & Deploy.")
        if country_id is not None:
            return self._toggle_phase_confirmation(
                country_id,
                Phase.COMBAT,
                lambda: self._execute_finish_combat_phase(player_id),
            )
        return self._execute_finish_combat_phase(player_id)

    def _execute_finish_combat_phase(self, player_id: str) -> MatchState:
        next_round = self._state.round_state.advance(
            player_id,
            expected_round=self._state.round_state.round_number,
            expected_phase=Phase.COMBAT,
        )
        next_countries, next_units = _eliminate_stranded_air_units(
            self._state.countries,
            self._state.tiles,
            self._state.units,
        )
        neutral_def_set = set(self._state.round_neutral_defense_units)
        next_casualties = {
            cid: dict(c_map) for cid, c_map in self._state.round_casualties.items()
        }
        for (cid, uid), u in self._state.units.items():
            if (cid, uid) not in next_units and not u.is_carrier_air and (cid, uid) not in neutral_def_set:
                c_cas = next_casualties.setdefault(cid, {})
                for troop, cnt in u.strength.items():
                    if cnt > 0:
                        c_cas[troop] = c_cas.get(troop, 0) + cnt
        for tid, tile in self._state.tiles.items():
            if tile.is_sea:
                self._sweep_unguarded_transports(
                    tid, next_units, next_countries, next_casualties
                )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=next_round,
            countries=next_countries,
            units=next_units,
            round_casualties=next_casualties,
            raided_sea_tiles=(),
            completed_sea_raids=(),
            phase_confirmations=(),
        )
        return self._state

    def land_air_unit(
        self, country_id: str, unit_id: str, to_tile_id: str
    ) -> MatchState:
        next_units = _land_air_unit(
            self._state.round_state,
            self._state.countries,
            self._state.tiles,
            self._state.units,
            country_id,
            unit_id,
            to_tile_id,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            units=next_units,
        )
        return self._state

    def merge_units(
        self, country_id: str, source_unit_id: str, target_unit_id: str
    ) -> MatchState:
        if self._state.round_state.phase == Phase.PLANNING and (
            self._state.turn_order_picker_queue or country_id in self._state.planning_bids
        ):
            raise ValueError("Cannot reorganize units after planning is confirmed.")
        next_countries, next_units = _merge_units(
            self._state.round_state,
            self._state.countries,
            self._state.units,
            country_id,
            source_unit_id,
            target_unit_id,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            units=next_units,
        )
        return self._state

    def split_unit(
        self, country_id: str, source_unit_id: str, split_strength: Mapping[str, int]
    ) -> MatchState:
        if self._state.round_state.phase == Phase.PLANNING and (
            self._state.turn_order_picker_queue or country_id in self._state.planning_bids
        ):
            raise ValueError("Cannot reorganize units after planning is confirmed.")
        next_countries, next_units = _split_unit(
            self._state.round_state,
            self._state.countries,
            self._state.units,
            country_id,
            source_unit_id,
            split_strength,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            units=next_units,
        )
        return self._state

    def finish_refit_phase(
        self, player_id: str, country_id: str | None = None
    ) -> MatchState:
        if country_id is not None:
            if any(sum(u_d.values()) > 0 for u_d in self._state.pending_deployments.get(country_id, {}).values()):
                raise ValueError("Deploy all pending units on tiles before confirming.")
            return self._toggle_phase_confirmation(
                country_id,
                Phase.REFIT_DEPLOY,
                lambda: self._execute_finish_refit_phase(player_id),
            )
        return self._execute_finish_refit_phase(player_id)

    def deploy_create_unit(
        self, country_id: str, tile_id: str, deploy_strength: Mapping[str, int]
    ) -> MatchState:
        next_countries, next_units, next_deps = _deploy_create_unit(
            self._state.round_state,
            self._state.countries,
            self._state.units,
            self._state.pending_deployments,
            country_id,
            tile_id,
            deploy_strength,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            units=next_units,
            pending_deployments=next_deps,
        )
        return self._state

    def deploy_add_to_unit(
        self,
        country_id: str,
        tile_id: str,
        target_unit_id: str,
        deploy_strength: Mapping[str, int],
    ) -> MatchState:
        next_units, next_deps = _deploy_add_to_unit(
            self._state.round_state,
            self._state.units,
            self._state.pending_deployments,
            country_id,
            tile_id,
            target_unit_id,
            deploy_strength,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            units=next_units,
            pending_deployments=next_deps,
        )
        return self._state

    def _execute_finish_refit_phase(self, player_id: str) -> MatchState:
        next_round, next_units = _finish_refit_phase(
            self._state.round_state,
            self._state.units,
            player_id,
        )
        next_countries = _apply_morale_pressures(
            self._state.countries,
            self._state.round_casualties,
            self._state.round_lost_tile_vp,
            self._state.round_extra_stress,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=next_round,
            countries=next_countries,
            units=next_units,
            round_casualties={},
            round_lost_tile_vp={},
            round_extra_stress={},
            round_neutral_defense_units=(),
            phase_confirmations=(),
        )
        return self._state

    def spend_medal_reduce_stress(self, country_id: str, count: int = 1) -> MatchState:
        next_countries = _spend_medal_reduce_stress(
            self._state.round_state,
            self._state.countries,
            country_id,
            count=count,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
        )
        return self._state

    def destroy_tile_infrastructure(self, tile_id: str) -> MatchState:
        tile = self._state.tiles.get(tile_id)
        if tile is None:
            raise ValueError(f"Unknown tile {tile_id!r}.")
        next_tiles = dict(self._state.tiles)
        next_tiles[tile_id] = replace(tile, railway_usable=False, port_usable=False)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            tiles=next_tiles,
        )
        return self._state

    def destroy_pending_deployment(
        self, country_id: str, tile_id: str, troop: str = ""
    ) -> MatchState:
        next_deps = {
            cid: {tid: dict(u_d) for tid, u_d in t_map.items()}
            for cid, t_map in self._state.pending_deployments.items()
        }
        c_deps = next_deps.get(country_id, {})
        t_deps = c_deps.get(tile_id, {})
        if not t_deps:
            return self._state
        target_troop = troop if (troop and t_deps.get(troop, 0) > 0) else next((k for k, v in t_deps.items() if v > 0), "")
        if target_troop:
            t_deps[target_troop] -= 1
            if t_deps[target_troop] <= 0:
                t_deps.pop(target_troop, None)
            if not t_deps:
                c_deps.pop(tile_id, None)
            if not c_deps:
                next_deps.pop(country_id, None)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            pending_deployments=next_deps,
        )
        return self._state

    def spend_medals_reduce_status(self, country_id: str) -> MatchState:
        next_countries = _spend_medals_reduce_status(
            self._state.round_state,
            self._state.countries,
            country_id,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
        )
        return self._state

    def destroy_tile_infrastructure(self, tile_id: str) -> MatchState:
        tile = self._state.tiles.get(tile_id)
        if tile is None:
            raise ValueError(f"Unknown tile {tile_id!r}.")
        next_tiles = dict(self._state.tiles)
        next_tiles[tile_id] = replace(tile, railway_usable=False, port_usable=False)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            tiles=next_tiles,
        )
        return self._state

    def destroy_pending_deployment(
        self, country_id: str, tile_id: str, troop: str = ""
    ) -> MatchState:
        next_deps = {
            cid: {tid: dict(u_d) for tid, u_d in t_map.items()}
            for cid, t_map in self._state.pending_deployments.items()
        }
        c_deps = next_deps.get(country_id, {})
        t_deps = c_deps.get(tile_id, {})
        if not t_deps:
            return self._state
        target_troop = troop if (troop and t_deps.get(troop, 0) > 0) else next((k for k, v in t_deps.items() if v > 0), "")
        if target_troop:
            t_deps[target_troop] -= 1
            if t_deps[target_troop] <= 0:
                t_deps.pop(target_troop, None)
            if not t_deps:
                c_deps.pop(tile_id, None)
            if not c_deps:
                next_deps.pop(country_id, None)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            pending_deployments=next_deps,
        )
        return self._state

    def resolve_morale(
        self, player_id: str, country_id: str | None = None
    ) -> MatchState:
        if country_id is not None:
            return self._toggle_phase_confirmation(
                country_id,
                Phase.MORALE,
                lambda: self._execute_resolve_morale(player_id),
            )
        return self._execute_resolve_morale(player_id)

    def _execute_resolve_morale(self, player_id: str) -> MatchState:
        rolled_countries = _resolve_morale(self._state.countries, self._state.units)
        next_countries, next_tiles, pending_discard, pending_desertion = _apply_status_penalties(
            rolled_countries,
            self._state.tiles,
            self._state.units,
        )
        if pending_discard or pending_desertion:
            self._state = replace(
                self._state,
                version=self._state.version + 1,
                countries=next_countries,
                tiles=next_tiles,
                morale_resolving_penalties=True,
                pending_resource_discard=pending_discard,
                pending_desertions=pending_desertion,
                phase_confirmations=(),
            )
            return self._state
        next_round = self._state.round_state.advance(
            player_id,
            expected_round=self._state.round_state.round_number,
            expected_phase=Phase.MORALE,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=next_round,
            countries=next_countries,
            tiles=next_tiles,
            morale_resolving_penalties=False,
            pending_resource_discard={},
            pending_desertions={},
            phase_confirmations=(),
        )
        return self._state

    def discard_morale_resources(
        self, country_id: str, payment: Mapping[str, int]
    ) -> MatchState:
        next_countries, next_pending = _discard_morale_resources(
            self._state.round_state,
            self._state.countries,
            self._state.pending_resource_discard,
            country_id,
            payment,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            pending_resource_discard=next_pending,
        )
        return self._state

    def desert_morale_troop(
        self, country_id: str, unit_id: str, troop: str, count: int = 1
    ) -> MatchState:
        next_countries, next_units, next_pending = _desert_morale_troop(
            self._state.round_state,
            self._state.countries,
            self._state.units,
            self._state.pending_desertions,
            country_id,
            unit_id,
            troop,
            count,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            units=next_units,
            pending_desertions=next_pending,
        )
        return self._state

    def finish_morale_penalties(
        self, player_id: str, country_id: str | None = None
    ) -> MatchState:
        if country_id is not None:
            if (
                int(self._state.pending_resource_discard.get(country_id, 0)) > 0
                or int(self._state.pending_desertions.get(country_id, 0)) > 0
            ):
                raise ValueError("Resolve all status penalties for this country first.")
            return self._toggle_phase_confirmation(
                country_id,
                Phase.MORALE,
                lambda: self._execute_finish_morale_penalties(player_id),
            )
        return self._execute_finish_morale_penalties(player_id)

    def _execute_finish_morale_penalties(self, player_id: str) -> MatchState:
        if self._state.pending_resource_discard or self._state.pending_desertions:
            raise ValueError("All countries must finish resolving status penalties.")
        next_round = self._state.round_state.advance(
            player_id,
            expected_round=self._state.round_state.round_number,
            expected_phase=Phase.MORALE,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=next_round,
            morale_resolving_penalties=False,
            phase_confirmations=(),
        )
        return self._state

    def submit_production(
        self,
        player_id: str,
        country_id: str,
        unit_counts: Mapping[str, int],
        relief_count: int = 0,
        relief_payment: Mapping[str, int] | None = None,
    ) -> MatchState:
        if self._state.round_state.phase != Phase.PRODUCTION:
            raise ValueError("Production can only be submitted during PRODUCTION phase.")
        country = self._state.countries.get(country_id)
        if country is None:
            raise ValueError(f"Unknown country {country_id!r}.")
        payment = dict(relief_payment or {})
        _, cleaned_units = _validate_production_order(
            country, unit_counts, relief_count, payment
        )
        next_orders = dict(self._state.production_orders)
        next_orders[country_id] = {
            "units": cleaned_units,
            "relief_count": int(relief_count),
            "relief_payment": {
                "oil": max(0, int(payment.get("oil", 0))),
                "iron": max(0, int(payment.get("iron", 0))),
                "osr": max(0, int(payment.get("osr", 0))),
            },
        }
        confirmed = list(self._state.phase_confirmations)
        if country_id not in confirmed:
            confirmed.append(country_id)

        if set(confirmed) == set(self._state.countries):
            return self._execute_production_and_next_round(player_id, next_orders)

        self._state = replace(
            self._state,
            version=self._state.version + 1,
            production_orders=next_orders,
            phase_confirmations=tuple(confirmed),
        )
        return self._state

    def cancel_production(self, country_id: str) -> MatchState:
        if self._state.round_state.phase != Phase.PRODUCTION:
            raise ValueError("Production can only be cancelled during PRODUCTION phase.")
        confirmed = [c for c in self._state.phase_confirmations if c != country_id]
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            phase_confirmations=tuple(confirmed),
        )
        return self._state

    def execute_trade(
        self, country_id: str, neutral_tile_id: str, give_resource: str
    ) -> MatchState:
        if self._state.production_assigning:
            raise ValueError("Trade must be declared before production assignment.")
        next_countries, next_traded = _execute_trade(
            self._state.round_state,
            self._state.countries,
            self._state.tiles,
            self._state.units,
            self._state.round_traded_countries,
            country_id,
            neutral_tile_id,
            give_resource,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            round_traded_countries=next_traded,
        )
        return self._state

    def _execute_production_and_next_round(
        self, player_id: str, production_orders: Mapping[str, Mapping]
    ) -> MatchState:
        next_round, next_countries, produced = _apply_production_orders(
            self._state.round_state,
            self._state.countries,
            production_orders,
            player_id,
        )
        if any(sum(u_map.values()) > 0 for u_map in produced.values()):
            self._state = replace(
                self._state,
                version=self._state.version + 1,
                countries=next_countries,
                production_orders={},
                production_assigning=True,
                production_pool=produced,
                phase_confirmations=(),
            )
            return self._state
        return self._advance_from_production_to_next_round(
            player_id, next_round, next_countries
        )

    def assign_production_unit(
        self, country_id: str, tile_id: str, troop: str, count: int = 1
    ) -> MatchState:
        next_pool, next_deps = _assign_production_unit(
            self._state.round_state,
            self._state.countries,
            self._state.tiles,
            self._state.production_pool,
            self._state.pending_deployments,
            country_id,
            tile_id,
            troop,
            count,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            production_pool=next_pool,
            pending_deployments=next_deps,
        )
        return self._state

    def unassign_production_unit(
        self, country_id: str, tile_id: str, troop: str, count: int = 1
    ) -> MatchState:
        next_pool, next_deps = _unassign_production_unit(
            self._state.round_state,
            self._state.production_pool,
            self._state.pending_deployments,
            country_id,
            tile_id,
            troop,
            count,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            production_pool=next_pool,
            pending_deployments=next_deps,
        )
        return self._state

    def finish_production_assignment(
        self, player_id: str, country_id: str | None = None
    ) -> MatchState:
        if country_id is not None:
            if sum(self._state.production_pool.get(country_id, {}).values()) > 0:
                raise ValueError("Assign all newly produced units to tiles first.")
            return self._toggle_phase_confirmation(
                country_id,
                Phase.PRODUCTION,
                lambda: self._execute_finish_production_assignment(player_id),
            )
        return self._execute_finish_production_assignment(player_id)

    def _execute_finish_production_assignment(self, player_id: str) -> MatchState:
        next_round = self._state.round_state.advance(
            player_id,
            expected_round=self._state.round_state.round_number,
            expected_phase=Phase.PRODUCTION,
        )
        return self._advance_from_production_to_next_round(
            player_id, next_round, self._state.countries
        )

    def _advance_from_production_to_next_round(
        self, player_id: str, next_round: Phase | object, next_countries: Mapping
    ) -> MatchState:
        collapsed_countries = _check_collapsed_nations(
            next_countries,
            self._state.tiles,
            self._state.units,
            self._state.turn_order,
        )
        winner, win_reason = _check_victory(
            self._state.scenario_id, collapsed_countries, self._state.units
        )
        # Automatically settle economy for the newly started round so it advances to PLANNING.
        econ_res = _settle_economy(
            next_round,
            collapsed_countries,
            self._state.tiles,
            player_id,
            expected_round=next_round.round_number,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=econ_res.round_state,
            countries=econ_res.countries,
            production_orders={},
            production_assigning=False,
            production_pool={},
            round_traded_countries=(),
            phase_confirmations=(),
            planning_bids={},
            planning_orders={},
            turn_order_picker_queue=(),
            turn_order=(),
            movement_order_states={},
            movement_turn_index=0,
            game_winner=winner or self._state.game_winner,
            game_over_reason=win_reason or self._state.game_over_reason,
        )
        return self._state

    def break_soviet_japanese_pact(self, country_id: str) -> MatchState:
        if not self._state.pact_active:
            raise ValueError("Soviet-Japanese Pact is not active.")
        if self._state.round_state.phase in (Phase.MORALE, Phase.PRODUCTION):
            raise ValueError("Pact cannot be broken during MORALE or PRODUCTION phase.")
        if country_id not in ("SOV", "JPN"):
            raise ValueError("Only SOV or JPN can break the Soviet-Japanese Pact.")
        next_countries = dict(self._state.countries)
        c_obj = next_countries[country_id]
        next_countries[country_id] = replace(c_obj, stress=c_obj.stress + 6)
        next_tiles = _update_conflict_markers(
            self._state.tiles,
            self._state.units,
            next_countries,
            pact_active=False,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            tiles=next_tiles,
            pact_active=False,
            pact_broken_by=country_id,
            pact_broken_round=self._state.round_state.round_number,
        )
        return self._state

    def combat_open_session(self, tile_id: str) -> MatchState:
        if self._state.round_state.phase != Phase.COMBAT:
            raise ValueError("Combat sessions can only be opened during COMBAT phase.")
        tile = self._state.tiles.get(tile_id)
        if tile is None or not tile.in_conflict or tile.conflict_flipped:
            raise ValueError(f"Tile {tile_id!r} has no active conflict.")
        if tile_id in self._state.combat_sessions:
            return self._state
        session = _open_combat_session(tile_id, tile, self._state.units)
        next_sessions = dict(self._state.combat_sessions)
        next_sessions[tile_id] = session
        self._state = replace(
            self._state, version=self._state.version + 1, combat_sessions=next_sessions
        )
        return self._state

    def combat_set_stance(
        self, country_id: str, tile_id: str, updates: list[dict]
    ) -> MatchState:
        session = self._state.combat_sessions.get(tile_id)
        if session is None:
            raise ValueError(f"No active combat session on {tile_id!r}.")
        next_session = _set_combat_stances(session, country_id, updates)
        next_sessions = dict(self._state.combat_sessions)
        next_sessions[tile_id] = next_session
        self._state = replace(
            self._state, version=self._state.version + 1, combat_sessions=next_sessions
        )
        return self._state

    def combat_confirm(
        self, country_id: str, tile_id: str, confirmed: bool = True
    ) -> MatchState:
        session = self._state.combat_sessions.get(tile_id)
        if session is None:
            raise ValueError(f"No active combat session on {tile_id!r}.")
        next_session = _confirm_combat_session(session, country_id, confirmed)
        next_sessions = dict(self._state.combat_sessions)
        next_sessions[tile_id] = next_session
        self._state = replace(
            self._state, version=self._state.version + 1, combat_sessions=next_sessions
        )
        return self._state

    def combat_roll_or_advance(self, tile_id: str) -> MatchState:
        session = self._state.combat_sessions.get(tile_id)
        if session is None:
            raise ValueError(f"No active combat session on {tile_id!r}.")
        next_session, next_countries, next_tiles = _roll_or_advance_combat(
            session, self._state.countries, self._state.tiles
        )
        next_sessions = dict(self._state.combat_sessions)
        next_sessions[tile_id] = next_session
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            tiles=next_tiles,
            combat_sessions=next_sessions,
        )
        return self._state

    def combat_assign_hit(
        self, country_id: str, tile_id: str, color: str, troop: str, stance: str
    ) -> MatchState:
        session = self._state.combat_sessions.get(tile_id)
        if session is None:
            raise ValueError(f"No active combat session on {tile_id!r}.")
        next_session = _assign_combat_hit(session, country_id, color, troop, stance)
        next_sessions = dict(self._state.combat_sessions)
        next_sessions[tile_id] = next_session
        self._state = replace(
            self._state, version=self._state.version + 1, combat_sessions=next_sessions
        )
        return self._state

    def combat_repair_unit(
        self, country_id: str, tile_id: str, troop: str, stance: str, resource: str
    ) -> MatchState:
        session = self._state.combat_sessions.get(tile_id)
        if session is None:
            raise ValueError(f"No active combat session on {tile_id!r}.")
        next_session, next_countries = _repair_combat_unit(
            session,
            country_id,
            troop,
            stance,
            resource,
            self._state.countries,
            self._state.tiles,
        )
        next_sessions = dict(self._state.combat_sessions)
        next_sessions[tile_id] = next_session
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            combat_sessions=next_sessions,
        )
        return self._state

    def combat_finalize(self, tile_id: str) -> MatchState:
        session = self._state.combat_sessions.get(tile_id)
        if session is None:
            raise ValueError(f"No active combat session on {tile_id!r}.")
        if session["stage"] != "done":
            raise ValueError("Combat cannot be finalized before all stages finish.")
        surviving = _tally_surviving_units(session)
        next_sessions = dict(self._state.combat_sessions)
        next_sessions.pop(tile_id, None)
        self._state = replace(self._state, combat_sessions=next_sessions)
        return self.resolve_tile_battle(tile_id, surviving)

    def skip_movement_order(
        self, player_id: str, country_id: str, order_index: int
    ) -> MatchState:
        order_states = self._state.movement_order_states
        if not order_states:
            order_states = {
                cid: tuple("pending" for _ in self._state.planning_orders.get(cid, []))
                for cid in self._state.countries
            }
        next_round_state, new_order_states, next_index, entry = _skip_movement_order(
            self._state.round_state,
            self._state.turn_order,
            order_states,
            self._state.movement_turn_index,
            country_id,
            order_index,
            player_id,
        )
        next_pending_carrier = self._state.carrier_pending_fleets
        next_confs = self._state.phase_confirmations
        if next_round_state.phase == Phase.CARRIER_AIRCRAFT:
            next_pending_carrier = _pending_carrier_fleets(self._state.units)
            if not next_pending_carrier:
                next_round_state = next_round_state.advance(
                    player_id,
                    expected_round=next_round_state.round_number,
                    expected_phase=Phase.CARRIER_AIRCRAFT,
                )
            else:
                next_confs = self._auto_carrier_confirmations(next_round_state.phase, next_pending_carrier)
        next_tiles = (
            _update_conflict_markers(self._state.tiles, self._state.units, self._state.countries)
            if next_round_state.phase == Phase.COMBAT
            else self._state.tiles
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=next_round_state,
            tiles=next_tiles,
            movement_order_states=new_order_states,
            movement_turn_index=next_index,
            movement_log=(*self._state.movement_log, entry),
            carrier_pending_fleets=next_pending_carrier,
            phase_confirmations=next_confs,
        )
        return self._state

    def deduct_country_resources(
        self, country_id: str, deltas: Mapping[str, int]
    ) -> MatchState:
        country = self._state.countries.get(country_id)
        if country is None:
            raise ValueError(f"Unknown country {country_id!r}.")
        sp = country.stockpile
        next_stockpile = Resources(
            oil=max(0, sp.oil - max(0, int(deltas.get("oil", 0)))),
            iron=max(0, sp.iron - max(0, int(deltas.get("iron", 0)))),
            osr=max(0, sp.osr - max(0, int(deltas.get("osr", 0)))),
        )
        next_countries = dict(self._state.countries)
        next_countries[country_id] = replace(country, stockpile=next_stockpile)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
        )
        return self._state

    def destroy_tile_infrastructure(self, tile_id: str) -> MatchState:
        tile = self._state.tiles.get(tile_id)
        if tile is None:
            raise ValueError(f"Unknown tile {tile_id!r}.")
        next_tiles = dict(self._state.tiles)
        next_tiles[tile_id] = replace(tile, railway_usable=False, port_usable=False)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            tiles=next_tiles,
        )
        return self._state

    def destroy_pending_deployment(
        self, country_id: str, tile_id: str, troop: str = ""
    ) -> MatchState:
        next_deps = {
            cid: {tid: dict(u_d) for tid, u_d in t_map.items()}
            for cid, t_map in self._state.pending_deployments.items()
        }
        c_deps = next_deps.get(country_id, {})
        t_deps = c_deps.get(tile_id, {})
        if not t_deps:
            return self._state
        target_troop = troop if (troop and t_deps.get(troop, 0) > 0) else next((k for k, v in t_deps.items() if v > 0), "")
        if target_troop:
            t_deps[target_troop] -= 1
            if t_deps[target_troop] <= 0:
                t_deps.pop(target_troop, None)
            if not t_deps:
                c_deps.pop(tile_id, None)
            if not c_deps:
                next_deps.pop(country_id, None)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            pending_deployments=next_deps,
        )
        return self._state

    def _sweep_unguarded_transports(
        self,
        sea_tile_id: str,
        next_units: dict[tuple[str, str], object],
        next_countries: dict[str, object],
        next_casualties: dict[str, dict[str, int]],
    ) -> None:
        pact = self._state.pact_active
        on_tile = [
            (key, u)
            for key, u in next_units.items()
            if u.tile_id == sea_tile_id and sum(u.strength.values()) > 0
        ]
        transports = [(key, u) for key, u in on_tile if u.unit_type == UnitType.ARMY]
        if not transports:
            return
        for (cid, uid), u in transports:
            has_enemy_air = any(
                ou.unit_type == UnitType.AIR_FORCE and _are_enemies(cid, ocid, pact_active=pact)
                for (ocid, _), ou in on_tile
            )
            has_enemy_navy = any(
                ou.unit_type == UnitType.NAVY and _are_enemies(cid, ocid, pact_active=pact)
                for (ocid, _), ou in on_tile
            )
            if not has_enemy_air and not has_enemy_navy:
                continue
            has_non_sub_guard = any(
                (
                    ou.unit_type == UnitType.AIR_FORCE
                    or (
                        ou.unit_type == UnitType.NAVY
                        and (
                            ou.strength.get("BB", 0) > 0
                            or ou.strength.get("CV", 0) > 0
                            or ou.strength.get("CR", 0) > 0
                        )
                    )
                )
                and not _are_enemies(cid, ocid, pact_active=pact)
                for (ocid, _), ou in on_tile
            )
            has_sub_guard = any(
                ou.unit_type == UnitType.NAVY
                and ou.strength.get("SS", 0) > 0
                and not _are_enemies(cid, ocid, pact_active=pact)
                for (ocid, _), ou in on_tile
            )
            guarded = has_non_sub_guard or (has_sub_guard and not has_enemy_air)
            if not guarded:
                c_cas = next_casualties.setdefault(cid, {})
                for troop, cnt in u.strength.items():
                    if cnt > 0:
                        c_cas[troop] = c_cas.get(troop, 0) + cnt
                next_units.pop((cid, uid), None)
                c_obj = next_countries.get(cid)
                if c_obj is not None:
                    next_countries[cid] = replace(
                        c_obj,
                        unit_ids=[x for x in c_obj.unit_ids if x != uid],
                    )

    def resolve_tile_battle(
        self, tile_id: str, surviving_units: list[dict]
    ) -> MatchState:
        tile = self._state.tiles.get(tile_id)
        if tile is None:
            raise ValueError(f"Unknown tile {tile_id!r}.")

        surviving_map: dict[tuple[str, str], dict[str, int]] = {}
        for entry in surviving_units:
            cid = str(entry.get("country_id", ""))
            uid = str(entry.get("unit_id", ""))
            raw_str = entry.get("strength", {})
            if cid and uid and isinstance(raw_str, Mapping):
                cleaned = {
                    str(k): int(v)
                    for k, v in raw_str.items()
                    if int(v) > 0
                }
                surviving_map[(cid, uid)] = cleaned

        neutral_def_set = set(self._state.round_neutral_defense_units)
        next_units = {}
        removed_by_country: dict[str, set[str]] = {}
        next_casualties = {
            cid: dict(c_map) for cid, c_map in self._state.round_casualties.items()
        }
        for key, unit in self._state.units.items():
            cid, uid = key
            if unit.tile_id != tile_id or (tile.is_sea and unit.unit_type == UnitType.ARMY):
                next_units[key] = unit
                continue
            new_strength = surviving_map.get(key, {})
            if key not in neutral_def_set:
                for troop, old_cnt in unit.strength.items():
                    lost = max(0, int(old_cnt) - int(new_strength.get(troop, 0)))
                    if lost > 0:
                        c_cas = next_casualties.setdefault(cid, {})
                        c_cas[troop] = c_cas.get(troop, 0) + lost
            if sum(new_strength.values()) > 0:
                next_units[key] = replace(
                    unit,
                    strength=new_strength,
                    used=(True if unit.unit_type == UnitType.AIR_FORCE else unit.used),
                )
            else:
                removed_by_country.setdefault(cid, set()).add(uid)

        next_countries = dict(self._state.countries)
        for cid, removed_ids in removed_by_country.items():
            country = next_countries.get(cid)
            if country is not None:
                next_countries[cid] = replace(
                    country,
                    unit_ids=[u for u in country.unit_ids if u not in removed_ids],
                )

        if tile.is_sea:
            self._sweep_unguarded_transports(
                tile_id, next_units, next_countries, next_casualties
            )

        present = list({
            cid
            for (cid, _), u in next_units.items()
            if u.tile_id == tile_id and sum(u.strength.values()) > 0
        })
        has_conflict = any(
            _are_enemies(present[i], present[j], pact_active=self._state.pact_active)
            for i in range(len(present))
            for j in range(i + 1, len(present))
        )
        army_present = list({
            cid
            for (cid, _), u in next_units.items()
            if u.tile_id == tile_id
            and u.unit_type == UnitType.ARMY
            and sum(u.strength.values()) > 0
        })
        next_lost_vp = dict(self._state.round_lost_tile_vp)
        next_deps = {
            cid: {tid: dict(u_d) for tid, u_d in t_map.items()}
            for cid, t_map in self._state.pending_deployments.items()
        }
        next_pact_active = self._state.pact_active
        if not tile.is_sea and not has_conflict and army_present:
            current_owner = next(
                (cid for cid, c in next_countries.items() if tile_id in c.tile_ids),
                None,
            )
            if current_owner not in army_present:
                orig_cid = tile.original_country_id
                orig_obj = next_countries.get(orig_cid) if orig_cid else None
                can_restore_orig = (
                    orig_cid is not None
                    and orig_obj is not None
                    and not orig_obj.is_collapsed
                    and orig_obj.status != CountryStatus.MASS_DESERTIONS
                    and not _are_enemies(orig_cid, army_present[0])
                )
                if can_restore_orig:
                    new_owner = orig_cid
                elif orig_cid in army_present:
                    new_owner = orig_cid
                else:
                    new_owner = army_present[0]

                for cid, country in list(next_countries.items()):
                    if cid != new_owner and tile_id in country.tile_ids:
                        next_countries[cid] = replace(
                            country,
                            tile_ids=[t for t in country.tile_ids if t != tile_id],
                        )
                # Capture pending units under construction on this tile (China cannot capture Air/Naval)
                captured_deps: dict[str, int] = {}
                for cid in list(next_deps.keys()):
                    if cid != new_owner and tile_id in next_deps[cid]:
                        c_tdeps = next_deps[cid].pop(tile_id, {})
                        for tr, cnt in c_tdeps.items():
                            if new_owner == "CHN" and tr in ("ftr", "bmr", "BB", "CV", "CR", "SS"):
                                continue
                            captured_deps[tr] = captured_deps.get(tr, 0) + cnt
                if captured_deps:
                    owner_deps = next_deps.setdefault(new_owner, {})
                    t_d = owner_deps.setdefault(tile_id, {})
                    for tr, cnt in captured_deps.items():
                        t_d[tr] = t_d.get(tr, 0) + cnt

                is_neutral_tile = tile_id.startswith("N") or current_owner is None
                pact_no_medal = (
                    self._state.pact_broken_round == self._state.round_state.round_number
                    and new_owner == self._state.pact_broken_by
                    and current_owner in ("SOV", "JPN")
                )
                medal_gain = 0 if (is_neutral_tile or pact_no_medal) else (3 if tile.is_capital else 1)

                owner_obj = next_countries.get(new_owner)
                if owner_obj is not None and tile_id not in owner_obj.tile_ids:
                    next_countries[new_owner] = replace(
                        owner_obj,
                        tile_ids=[*owner_obj.tile_ids, tile_id],
                        medals=owner_obj.medals + medal_gain,
                    )
                if current_owner is not None and tile.victory_points > 0:
                    next_lost_vp[current_owner] = next_lost_vp.get(current_owner, 0) + tile.victory_points
                if tile_id in ("R1", "G1"):
                    next_pact_active = False

        next_tiles = dict(self._state.tiles)
        next_tiles[tile_id] = replace(
            tile,
            in_conflict=has_conflict,
            conflict_flipped=has_conflict,
        )

        winner, win_reason = _check_victory(
            self._state.scenario_id, next_countries, next_units
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            tiles=next_tiles,
            units=next_units,
            pending_deployments=next_deps,
            round_casualties=next_casualties,
            round_lost_tile_vp=next_lost_vp,
            pact_active=next_pact_active,
            game_winner=winner or self._state.game_winner,
            game_over_reason=win_reason or self._state.game_over_reason,
        )
        return self._state

    def append_battle_report(self, report: dict) -> MatchState:
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            battle_reports=(*self._state.battle_reports, dict(report)),
        )
        return self._state

    def execute_sea_raid(self, sea_tile_id: str) -> MatchState:
        if self._state.round_state.phase != Phase.COMBAT:
            raise ValueError("Sea raids can only be executed during COMBAT phase.")
        pending = self._state._compute_pending_sea_raids()
        raid = next((r for r in pending if r["sea_tile_id"] == sea_tile_id), None)
        if raid is None:
            raise ValueError(f"No pending sea raid on {sea_tile_id!r}.")

        faces = (
            ["yellow"] * 4
            + ["blue"] * 3
            + ["green"] * 2
            + ["red"]
            + ["white"]
            + ["black"]
        )
        rolled = {"yellow": 0, "blue": 0, "green": 0, "red": 0, "white": 0, "black": 0}
        for _ in range(int(raid["dice_count"])):
            rolled[choice(faces)] += 1

        rem_oil = rolled["red"]
        rem_iron = rolled["blue"]
        rem_osr = rolled["yellow"]
        next_countries = dict(self._state.countries)
        losses_by_owner: dict[str, dict[str, int]] = {}

        for tgt in raid["targets"]:
            owner = str(tgt["owner"])
            res = tgt["resources"]
            country = next_countries.get(owner)
            if country is None:
                continue
            sp = country.stockpile
            loss_oil = min(rem_oil, int(res["oil"]), sp.oil)
            loss_iron = min(rem_iron, int(res["iron"]), sp.iron)
            loss_osr = min(rem_osr, int(res["osr"]), sp.osr)
            rem_oil -= loss_oil
            rem_iron -= loss_iron
            rem_osr -= loss_osr
            if loss_oil + loss_iron + loss_osr > 0:
                next_countries[owner] = replace(
                    country,
                    stockpile=Resources(
                        oil=sp.oil - loss_oil,
                        iron=sp.iron - loss_iron,
                        osr=sp.osr - loss_osr,
                    ),
                )
                lo = losses_by_owner.setdefault(owner, {"oil": 0, "iron": 0, "osr": 0})
                lo["oil"] += loss_oil
                lo["iron"] += loss_iron
                lo["osr"] += loss_osr

        roll_str = " ".join(
            f"{lbl}{rolled[c]}"
            for c, lbl in (("yellow", "黄"), ("blue", "蓝"), ("green", "绿"), ("red", "红"), ("white", "白"), ("black", "黑"))
            if rolled[c] > 0
        ) or "无"
        loss_parts = [
            f"{cid}[-{d['oil']}油 -{d['iron']}钢 -{d['osr']}民]"
            for cid, d in losses_by_owner.items()
        ]
        summary = f"投 {raid['dice_count']} 骰 [{roll_str}] → " + ("，".join(loss_parts) if loss_parts else "无资源损失")
        report = {"tile_id": sea_tile_id, "stage": "袭击", "summary": summary}
        total_losses = {
            "oil": sum(d["oil"] for d in losses_by_owner.values()),
            "iron": sum(d["iron"] for d in losses_by_owner.values()),
            "osr": sum(d["osr"] for d in losses_by_owner.values()),
        }
        completed_entry = {
            "sea_tile_id": sea_tile_id,
            "raider_countries": list(raid.get("raider_countries", [])),
            "target_countries": list(raid.get("target_countries", [])),
            "dice_count": int(raid["dice_count"]),
            "targets": list(raid["targets"]),
            "losses_by_owner": losses_by_owner,
            "total_losses": total_losses,
        }

        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            raided_sea_tiles=(*self._state.raided_sea_tiles, sea_tile_id),
            completed_sea_raids=(*self._state.completed_sea_raids, completed_entry),
            battle_reports=(*self._state.battle_reports, report),
        )
        return self._state

    def finish_combat_phase(
        self, player_id: str, country_id: str | None = None
    ) -> MatchState:
        if self._state.round_state.phase != Phase.COMBAT:
            raise ValueError("Not in COMBAT phase.")
        if any(t.in_conflict and not t.conflict_flipped for t in self._state.tiles.values()):
            raise ValueError("Resolve all active conflicts before entering Refit & Deploy.")
        if self._state._compute_pending_sea_raids():
            raise ValueError("Execute all pending port/convoy raids before entering Refit & Deploy.")
        if country_id is not None:
            return self._toggle_phase_confirmation(
                country_id,
                Phase.COMBAT,
                lambda: self._execute_finish_combat_phase(player_id),
            )
        return self._execute_finish_combat_phase(player_id)

    def _execute_finish_combat_phase(self, player_id: str) -> MatchState:
        next_round = self._state.round_state.advance(
            player_id,
            expected_round=self._state.round_state.round_number,
            expected_phase=Phase.COMBAT,
        )
        next_countries, next_units = _eliminate_stranded_air_units(
            self._state.countries,
            self._state.tiles,
            self._state.units,
        )
        neutral_def_set = set(self._state.round_neutral_defense_units)
        next_casualties = {
            cid: dict(c_map) for cid, c_map in self._state.round_casualties.items()
        }
        for (cid, uid), u in self._state.units.items():
            if (cid, uid) not in next_units and not u.is_carrier_air and (cid, uid) not in neutral_def_set:
                c_cas = next_casualties.setdefault(cid, {})
                for troop, cnt in u.strength.items():
                    if cnt > 0:
                        c_cas[troop] = c_cas.get(troop, 0) + cnt
        for tid, tile in self._state.tiles.items():
            if tile.is_sea:
                self._sweep_unguarded_transports(
                    tid, next_units, next_countries, next_casualties
                )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=next_round,
            countries=next_countries,
            units=next_units,
            round_casualties=next_casualties,
            raided_sea_tiles=(),
            completed_sea_raids=(),
            phase_confirmations=(),
        )
        return self._state

    def land_air_unit(
        self, country_id: str, unit_id: str, to_tile_id: str
    ) -> MatchState:
        next_units = _land_air_unit(
            self._state.round_state,
            self._state.countries,
            self._state.tiles,
            self._state.units,
            country_id,
            unit_id,
            to_tile_id,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            units=next_units,
        )
        return self._state

    def merge_units(
        self, country_id: str, source_unit_id: str, target_unit_id: str
    ) -> MatchState:
        if self._state.round_state.phase == Phase.PLANNING and (
            self._state.turn_order_picker_queue or country_id in self._state.planning_bids
        ):
            raise ValueError("Cannot reorganize units after planning is confirmed.")
        next_countries, next_units = _merge_units(
            self._state.round_state,
            self._state.countries,
            self._state.units,
            country_id,
            source_unit_id,
            target_unit_id,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            units=next_units,
        )
        return self._state

    def split_unit(
        self, country_id: str, source_unit_id: str, split_strength: Mapping[str, int]
    ) -> MatchState:
        if self._state.round_state.phase == Phase.PLANNING and (
            self._state.turn_order_picker_queue or country_id in self._state.planning_bids
        ):
            raise ValueError("Cannot reorganize units after planning is confirmed.")
        next_countries, next_units = _split_unit(
            self._state.round_state,
            self._state.countries,
            self._state.units,
            country_id,
            source_unit_id,
            split_strength,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            units=next_units,
        )
        return self._state

    def finish_refit_phase(
        self, player_id: str, country_id: str | None = None
    ) -> MatchState:
        if country_id is not None:
            if any(sum(u_d.values()) > 0 for u_d in self._state.pending_deployments.get(country_id, {}).values()):
                raise ValueError("Deploy all pending units on tiles before confirming.")
            return self._toggle_phase_confirmation(
                country_id,
                Phase.REFIT_DEPLOY,
                lambda: self._execute_finish_refit_phase(player_id),
            )
        return self._execute_finish_refit_phase(player_id)

    def deploy_create_unit(
        self, country_id: str, tile_id: str, deploy_strength: Mapping[str, int]
    ) -> MatchState:
        next_countries, next_units, next_deps = _deploy_create_unit(
            self._state.round_state,
            self._state.countries,
            self._state.units,
            self._state.pending_deployments,
            country_id,
            tile_id,
            deploy_strength,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            units=next_units,
            pending_deployments=next_deps,
        )
        return self._state

    def deploy_add_to_unit(
        self,
        country_id: str,
        tile_id: str,
        target_unit_id: str,
        deploy_strength: Mapping[str, int],
    ) -> MatchState:
        next_units, next_deps = _deploy_add_to_unit(
            self._state.round_state,
            self._state.units,
            self._state.pending_deployments,
            country_id,
            tile_id,
            target_unit_id,
            deploy_strength,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            units=next_units,
            pending_deployments=next_deps,
        )
        return self._state

    def _execute_finish_refit_phase(self, player_id: str) -> MatchState:
        next_round, next_units = _finish_refit_phase(
            self._state.round_state,
            self._state.units,
            player_id,
        )
        next_countries = _apply_morale_pressures(
            self._state.countries,
            self._state.round_casualties,
            self._state.round_lost_tile_vp,
            self._state.round_extra_stress,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=next_round,
            countries=next_countries,
            units=next_units,
            round_casualties={},
            round_lost_tile_vp={},
            round_extra_stress={},
            round_neutral_defense_units=(),
            phase_confirmations=(),
        )
        return self._state

    def spend_medal_reduce_stress(self, country_id: str, count: int = 1) -> MatchState:
        next_countries = _spend_medal_reduce_stress(
            self._state.round_state,
            self._state.countries,
            country_id,
            count=count,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
        )
        return self._state

    def destroy_tile_infrastructure(self, tile_id: str) -> MatchState:
        tile = self._state.tiles.get(tile_id)
        if tile is None:
            raise ValueError(f"Unknown tile {tile_id!r}.")
        next_tiles = dict(self._state.tiles)
        next_tiles[tile_id] = replace(tile, railway_usable=False, port_usable=False)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            tiles=next_tiles,
        )
        return self._state

    def destroy_pending_deployment(
        self, country_id: str, tile_id: str, troop: str = ""
    ) -> MatchState:
        next_deps = {
            cid: {tid: dict(u_d) for tid, u_d in t_map.items()}
            for cid, t_map in self._state.pending_deployments.items()
        }
        c_deps = next_deps.get(country_id, {})
        t_deps = c_deps.get(tile_id, {})
        if not t_deps:
            return self._state
        target_troop = troop if (troop and t_deps.get(troop, 0) > 0) else next((k for k, v in t_deps.items() if v > 0), "")
        if target_troop:
            t_deps[target_troop] -= 1
            if t_deps[target_troop] <= 0:
                t_deps.pop(target_troop, None)
            if not t_deps:
                c_deps.pop(tile_id, None)
            if not c_deps:
                next_deps.pop(country_id, None)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            pending_deployments=next_deps,
        )
        return self._state

    def spend_medals_reduce_status(self, country_id: str) -> MatchState:
        next_countries = _spend_medals_reduce_status(
            self._state.round_state,
            self._state.countries,
            country_id,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
        )
        return self._state

    def destroy_tile_infrastructure(self, tile_id: str) -> MatchState:
        tile = self._state.tiles.get(tile_id)
        if tile is None:
            raise ValueError(f"Unknown tile {tile_id!r}.")
        next_tiles = dict(self._state.tiles)
        next_tiles[tile_id] = replace(tile, railway_usable=False, port_usable=False)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            tiles=next_tiles,
        )
        return self._state

    def destroy_pending_deployment(
        self, country_id: str, tile_id: str, troop: str = ""
    ) -> MatchState:
        next_deps = {
            cid: {tid: dict(u_d) for tid, u_d in t_map.items()}
            for cid, t_map in self._state.pending_deployments.items()
        }
        c_deps = next_deps.get(country_id, {})
        t_deps = c_deps.get(tile_id, {})
        if not t_deps:
            return self._state
        target_troop = troop if (troop and t_deps.get(troop, 0) > 0) else next((k for k, v in t_deps.items() if v > 0), "")
        if target_troop:
            t_deps[target_troop] -= 1
            if t_deps[target_troop] <= 0:
                t_deps.pop(target_troop, None)
            if not t_deps:
                c_deps.pop(tile_id, None)
            if not c_deps:
                next_deps.pop(country_id, None)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            pending_deployments=next_deps,
        )
        return self._state

    def resolve_morale(
        self, player_id: str, country_id: str | None = None
    ) -> MatchState:
        if country_id is not None:
            return self._toggle_phase_confirmation(
                country_id,
                Phase.MORALE,
                lambda: self._execute_resolve_morale(player_id),
            )
        return self._execute_resolve_morale(player_id)

    def _execute_resolve_morale(self, player_id: str) -> MatchState:
        rolled_countries = _resolve_morale(self._state.countries, self._state.units)
        next_countries, next_tiles, pending_discard, pending_desertion = _apply_status_penalties(
            rolled_countries,
            self._state.tiles,
            self._state.units,
        )
        if pending_discard or pending_desertion:
            self._state = replace(
                self._state,
                version=self._state.version + 1,
                countries=next_countries,
                tiles=next_tiles,
                morale_resolving_penalties=True,
                pending_resource_discard=pending_discard,
                pending_desertions=pending_desertion,
                phase_confirmations=(),
            )
            return self._state
        next_round = self._state.round_state.advance(
            player_id,
            expected_round=self._state.round_state.round_number,
            expected_phase=Phase.MORALE,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=next_round,
            countries=next_countries,
            tiles=next_tiles,
            morale_resolving_penalties=False,
            pending_resource_discard={},
            pending_desertions={},
            phase_confirmations=(),
        )
        return self._state

    def discard_morale_resources(
        self, country_id: str, payment: Mapping[str, int]
    ) -> MatchState:
        next_countries, next_pending = _discard_morale_resources(
            self._state.round_state,
            self._state.countries,
            self._state.pending_resource_discard,
            country_id,
            payment,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            pending_resource_discard=next_pending,
        )
        return self._state

    def desert_morale_troop(
        self, country_id: str, unit_id: str, troop: str, count: int = 1
    ) -> MatchState:
        next_countries, next_units, next_pending = _desert_morale_troop(
            self._state.round_state,
            self._state.countries,
            self._state.units,
            self._state.pending_desertions,
            country_id,
            unit_id,
            troop,
            count,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            units=next_units,
            pending_desertions=next_pending,
        )
        return self._state

    def finish_morale_penalties(
        self, player_id: str, country_id: str | None = None
    ) -> MatchState:
        if country_id is not None:
            if (
                int(self._state.pending_resource_discard.get(country_id, 0)) > 0
                or int(self._state.pending_desertions.get(country_id, 0)) > 0
            ):
                raise ValueError("Resolve all status penalties for this country first.")
            return self._toggle_phase_confirmation(
                country_id,
                Phase.MORALE,
                lambda: self._execute_finish_morale_penalties(player_id),
            )
        return self._execute_finish_morale_penalties(player_id)

    def _execute_finish_morale_penalties(self, player_id: str) -> MatchState:
        if self._state.pending_resource_discard or self._state.pending_desertions:
            raise ValueError("All countries must finish resolving status penalties.")
        next_round = self._state.round_state.advance(
            player_id,
            expected_round=self._state.round_state.round_number,
            expected_phase=Phase.MORALE,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=next_round,
            morale_resolving_penalties=False,
            phase_confirmations=(),
        )
        return self._state

    def submit_production(
        self,
        player_id: str,
        country_id: str,
        unit_counts: Mapping[str, int],
        relief_count: int = 0,
        relief_payment: Mapping[str, int] | None = None,
    ) -> MatchState:
        if self._state.round_state.phase != Phase.PRODUCTION:
            raise ValueError("Production can only be submitted during PRODUCTION phase.")
        country = self._state.countries.get(country_id)
        if country is None:
            raise ValueError(f"Unknown country {country_id!r}.")
        payment = dict(relief_payment or {})
        _, cleaned_units = _validate_production_order(
            country, unit_counts, relief_count, payment
        )
        next_orders = dict(self._state.production_orders)
        next_orders[country_id] = {
            "units": cleaned_units,
            "relief_count": int(relief_count),
            "relief_payment": {
                "oil": max(0, int(payment.get("oil", 0))),
                "iron": max(0, int(payment.get("iron", 0))),
                "osr": max(0, int(payment.get("osr", 0))),
            },
        }
        confirmed = list(self._state.phase_confirmations)
        if country_id not in confirmed:
            confirmed.append(country_id)

        if set(confirmed) == set(self._state.countries):
            return self._execute_production_and_next_round(player_id, next_orders)

        self._state = replace(
            self._state,
            version=self._state.version + 1,
            production_orders=next_orders,
            phase_confirmations=tuple(confirmed),
        )
        return self._state

    def cancel_production(self, country_id: str) -> MatchState:
        if self._state.round_state.phase != Phase.PRODUCTION:
            raise ValueError("Production can only be cancelled during PRODUCTION phase.")
        confirmed = [c for c in self._state.phase_confirmations if c != country_id]
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            phase_confirmations=tuple(confirmed),
        )
        return self._state

    def execute_trade(
        self, country_id: str, neutral_tile_id: str, give_resource: str
    ) -> MatchState:
        if self._state.production_assigning:
            raise ValueError("Trade must be declared before production assignment.")
        next_countries, next_traded = _execute_trade(
            self._state.round_state,
            self._state.countries,
            self._state.tiles,
            self._state.units,
            self._state.round_traded_countries,
            country_id,
            neutral_tile_id,
            give_resource,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            round_traded_countries=next_traded,
        )
        return self._state

    def _execute_production_and_next_round(
        self, player_id: str, production_orders: Mapping[str, Mapping]
    ) -> MatchState:
        next_round, next_countries, produced = _apply_production_orders(
            self._state.round_state,
            self._state.countries,
            production_orders,
            player_id,
        )
        if any(sum(u_map.values()) > 0 for u_map in produced.values()):
            self._state = replace(
                self._state,
                version=self._state.version + 1,
                countries=next_countries,
                production_orders={},
                production_assigning=True,
                production_pool=produced,
                phase_confirmations=(),
            )
            return self._state
        return self._advance_from_production_to_next_round(
            player_id, next_round, next_countries
        )

    def assign_production_unit(
        self, country_id: str, tile_id: str, troop: str, count: int = 1
    ) -> MatchState:
        next_pool, next_deps = _assign_production_unit(
            self._state.round_state,
            self._state.countries,
            self._state.tiles,
            self._state.production_pool,
            self._state.pending_deployments,
            country_id,
            tile_id,
            troop,
            count,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            production_pool=next_pool,
            pending_deployments=next_deps,
        )
        return self._state

    def unassign_production_unit(
        self, country_id: str, tile_id: str, troop: str, count: int = 1
    ) -> MatchState:
        next_pool, next_deps = _unassign_production_unit(
            self._state.round_state,
            self._state.production_pool,
            self._state.pending_deployments,
            country_id,
            tile_id,
            troop,
            count,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            production_pool=next_pool,
            pending_deployments=next_deps,
        )
        return self._state

    def finish_production_assignment(
        self, player_id: str, country_id: str | None = None
    ) -> MatchState:
        if country_id is not None:
            if sum(self._state.production_pool.get(country_id, {}).values()) > 0:
                raise ValueError("Assign all newly produced units to tiles first.")
            return self._toggle_phase_confirmation(
                country_id,
                Phase.PRODUCTION,
                lambda: self._execute_finish_production_assignment(player_id),
            )
        return self._execute_finish_production_assignment(player_id)

    def _execute_finish_production_assignment(self, player_id: str) -> MatchState:
        next_round = self._state.round_state.advance(
            player_id,
            expected_round=self._state.round_state.round_number,
            expected_phase=Phase.PRODUCTION,
        )
        return self._advance_from_production_to_next_round(
            player_id, next_round, self._state.countries
        )

    def _advance_from_production_to_next_round(
        self, player_id: str, next_round: Phase | object, next_countries: Mapping
    ) -> MatchState:
        collapsed_countries = _check_collapsed_nations(
            next_countries,
            self._state.tiles,
            self._state.units,
            self._state.turn_order,
        )
        winner, win_reason = _check_victory(
            self._state.scenario_id, collapsed_countries, self._state.units
        )
        # Automatically settle economy for the newly started round so it advances to PLANNING.
        econ_res = _settle_economy(
            next_round,
            collapsed_countries,
            self._state.tiles,
            player_id,
            expected_round=next_round.round_number,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=econ_res.round_state,
            countries=econ_res.countries,
            production_orders={},
            production_assigning=False,
            production_pool={},
            round_traded_countries=(),
            phase_confirmations=(),
            planning_bids={},
            planning_orders={},
            turn_order_picker_queue=(),
            turn_order=(),
            movement_order_states={},
            movement_turn_index=0,
            game_winner=winner or self._state.game_winner,
            game_over_reason=win_reason or self._state.game_over_reason,
        )
        return self._state

    def break_soviet_japanese_pact(self, country_id: str) -> MatchState:
        if not self._state.pact_active:
            raise ValueError("Soviet-Japanese Pact is not active.")
        if self._state.round_state.phase in (Phase.MORALE, Phase.PRODUCTION):
            raise ValueError("Pact cannot be broken during MORALE or PRODUCTION phase.")
        if country_id not in ("SOV", "JPN"):
            raise ValueError("Only SOV or JPN can break the Soviet-Japanese Pact.")
        next_countries = dict(self._state.countries)
        c_obj = next_countries[country_id]
        next_countries[country_id] = replace(c_obj, stress=c_obj.stress + 6)
        next_tiles = _update_conflict_markers(
            self._state.tiles,
            self._state.units,
            next_countries,
            pact_active=False,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            tiles=next_tiles,
            pact_active=False,
            pact_broken_by=country_id,
            pact_broken_round=self._state.round_state.round_number,
        )
        return self._state

    def combat_open_session(self, tile_id: str) -> MatchState:
        if self._state.round_state.phase != Phase.COMBAT:
            raise ValueError("Combat sessions can only be opened during COMBAT phase.")
        tile = self._state.tiles.get(tile_id)
        if tile is None or not tile.in_conflict or tile.conflict_flipped:
            raise ValueError(f"Tile {tile_id!r} has no active conflict.")
        if tile_id in self._state.combat_sessions:
            return self._state
        session = _open_combat_session(tile_id, tile, self._state.units)
        next_sessions = dict(self._state.combat_sessions)
        next_sessions[tile_id] = session
        self._state = replace(
            self._state, version=self._state.version + 1, combat_sessions=next_sessions
        )
        return self._state

    def combat_set_stance(
        self, country_id: str, tile_id: str, updates: list[dict]
    ) -> MatchState:
        session = self._state.combat_sessions.get(tile_id)
        if session is None:
            raise ValueError(f"No active combat session on {tile_id!r}.")
        next_session = _set_combat_stances(session, country_id, updates)
        next_sessions = dict(self._state.combat_sessions)
        next_sessions[tile_id] = next_session
        self._state = replace(
            self._state, version=self._state.version + 1, combat_sessions=next_sessions
        )
        return self._state

    def combat_confirm(
        self, country_id: str, tile_id: str, confirmed: bool = True
    ) -> MatchState:
        session = self._state.combat_sessions.get(tile_id)
        if session is None:
            raise ValueError(f"No active combat session on {tile_id!r}.")
        next_session = _confirm_combat_session(session, country_id, confirmed)
        next_sessions = dict(self._state.combat_sessions)
        next_sessions[tile_id] = next_session
        self._state = replace(
            self._state, version=self._state.version + 1, combat_sessions=next_sessions
        )
        return self._state

    def combat_roll_or_advance(self, tile_id: str) -> MatchState:
        session = self._state.combat_sessions.get(tile_id)
        if session is None:
            raise ValueError(f"No active combat session on {tile_id!r}.")
        next_session, next_countries, next_tiles = _roll_or_advance_combat(
            session, self._state.countries, self._state.tiles
        )
        next_sessions = dict(self._state.combat_sessions)
        next_sessions[tile_id] = next_session
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            tiles=next_tiles,
            combat_sessions=next_sessions,
        )
        return self._state

    def combat_assign_hit(
        self, country_id: str, tile_id: str, color: str, troop: str, stance: str
    ) -> MatchState:
        session = self._state.combat_sessions.get(tile_id)
        if session is None:
            raise ValueError(f"No active combat session on {tile_id!r}.")
        next_session = _assign_combat_hit(session, country_id, color, troop, stance)
        next_sessions = dict(self._state.combat_sessions)
        next_sessions[tile_id] = next_session
        self._state = replace(
            self._state, version=self._state.version + 1, combat_sessions=next_sessions
        )
        return self._state

    def combat_repair_unit(
        self, country_id: str, tile_id: str, troop: str, stance: str, resource: str
    ) -> MatchState:
        session = self._state.combat_sessions.get(tile_id)
        if session is None:
            raise ValueError(f"No active combat session on {tile_id!r}.")
        next_session, next_countries = _repair_combat_unit(
            session,
            country_id,
            troop,
            stance,
            resource,
            self._state.countries,
            self._state.tiles,
        )
        next_sessions = dict(self._state.combat_sessions)
        next_sessions[tile_id] = next_session
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            combat_sessions=next_sessions,
        )
        return self._state

    def combat_finalize(self, tile_id: str) -> MatchState:
        session = self._state.combat_sessions.get(tile_id)
        if session is None:
            raise ValueError(f"No active combat session on {tile_id!r}.")
        if session["stage"] != "done":
            raise ValueError("Combat cannot be finalized before all stages finish.")
        surviving = _tally_surviving_units(session)
        next_sessions = dict(self._state.combat_sessions)
        next_sessions.pop(tile_id, None)
        self._state = replace(self._state, combat_sessions=next_sessions)
        return self.resolve_tile_battle(tile_id, surviving)

    def dispatch_carrier_aircraft(
        self, player_id: str, country_id: str, fleet_unit_id: str, to_tile_id: str
    ) -> MatchState:
        (
            next_round_state,
            updated_countries,
            updated_tiles,
            updated_units,
            remaining,
        ) = _dispatch_carrier_aircraft(
            self._state.round_state,
            self._state.countries,
            self._state.tiles,
            self._state.units,
            self._state.carrier_pending_fleets,
            country_id,
            fleet_unit_id,
            to_tile_id,
            player_id,
            pact_active=self._state.pact_active,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=next_round_state,
            countries=updated_countries,
            tiles=updated_tiles,
            units=updated_units,
            carrier_pending_fleets=remaining,
        )
        return self._state

    def finish_carrier_phase(
        self, player_id: str, country_id: str | None = None
    ) -> MatchState:
        if country_id is not None:
            return self._toggle_phase_confirmation(
                country_id,
                Phase.CARRIER_AIRCRAFT,
                lambda: self._execute_finish_carrier_phase(player_id),
            )
        return self._execute_finish_carrier_phase(player_id)

    def _execute_finish_carrier_phase(self, player_id: str) -> MatchState:
        next_round_state, updated_tiles = _finish_carrier_phase(
            self._state.round_state,
            self._state.tiles,
            self._state.units,
            player_id,
        )
        updated_tiles = _update_conflict_markers(
            updated_tiles,
            self._state.units,
            self._state.countries,
            pact_active=self._state.pact_active,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=next_round_state,
            tiles=updated_tiles,
            carrier_pending_fleets=(),
            phase_confirmations=(),
        )
        return self._state

    def _auto_carrier_confirmations(
        self, phase: Phase, pending_carrier: tuple
    ) -> tuple[str, ...]:
        if phase != Phase.CARRIER_AIRCRAFT:
            return ()
        pending_cids = {
            str(entry["country_id"] if isinstance(entry, Mapping) else entry[0])
            for entry in pending_carrier
        }
        return tuple(cid for cid in self._state.countries if cid not in pending_cids)

    def _toggle_phase_confirmation(
        self, country_id: str, expected_phase: Phase, on_all_confirmed
    ) -> MatchState:
        if self._state.round_state.phase != expected_phase:
            raise ValueError(f"Expected phase {expected_phase.name}.")
        if country_id not in self._state.countries:
            raise ValueError(f"Unknown country {country_id!r}.")
        confirmed = list(self._state.phase_confirmations)
        if country_id in confirmed:
            confirmed.remove(country_id)
        else:
            confirmed.append(country_id)
        if set(confirmed) == set(self._state.countries):
            return on_all_confirmed()
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            phase_confirmations=tuple(confirmed),
        )
        return self._state

    def execute_trade(
        self, country_id: str, neutral_tile_id: str, give_resource: str
    ) -> MatchState:
        if self._state.production_assigning:
            raise ValueError("Trade must be declared before production assignment.")
        next_countries, next_traded = _execute_trade(
            self._state.round_state,
            self._state.countries,
            self._state.tiles,
            self._state.units,
            self._state.round_traded_countries,
            country_id,
            neutral_tile_id,
            give_resource,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            round_traded_countries=next_traded,
        )
        return self._state

    def submit_planning(
        self, country_id: str, oil_bid: int, orders: list[dict]
    ) -> MatchState:
        if self._state.round_state.phase != Phase.PLANNING:
            raise ValueError("Planning can only be submitted during the PLANNING phase.")
        if country_id not in self._state.countries:
            raise ValueError(f"Unknown country {country_id!r}.")
        if self._state.turn_order_picker_queue:
            raise ValueError("All players have already confirmed planning.")
        if type(oil_bid) is not int or oil_bid < 0:
            raise ValueError("Oil bid must be a non-negative integer.")
        max_orders = self._state.countries[country_id].max_planning_orders
        if len(orders) > max_orders:
            raise ValueError(f"Planning orders exceed limit ({max_orders}).")

        bids = dict(self._state.planning_bids)
        bids[country_id] = oil_bid
        all_orders = dict(self._state.planning_orders)
        all_orders[country_id] = list(orders)

        picker_queue: tuple[str, ...] = ()
        turn_order = tuple(None for _ in self._state.countries)
        if set(bids) == set(self._state.countries):
            ranked_countries = sorted(bids, key=bids.__getitem__, reverse=True)
            pickers: list[str] = []
            for _, group in groupby(ranked_countries, key=bids.__getitem__):
                tied_countries = list(group)
                if len(tied_countries) > 1:
                    shuffle(tied_countries)
                pickers.extend(tied_countries)
            picker_queue = tuple(pickers)

        self._state = replace(
            self._state,
            version=self._state.version + 1,
            planning_bids=bids,
            planning_orders=all_orders,
            turn_order_picker_queue=picker_queue,
            turn_order=turn_order,
        )
        return self._state

    def cancel_planning(self, country_id: str) -> MatchState:
        if self._state.round_state.phase != Phase.PLANNING:
            raise ValueError("Planning can only be cancelled during the PLANNING phase.")
        if self._state.turn_order_picker_queue:
            raise ValueError("Cannot cancel after all players have confirmed.")
        bids = dict(self._state.planning_bids)
        bids.pop(country_id, None)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            planning_bids=bids,
        )
        return self._state

    def pick_turn_order_slot(
        self, player_id: str, country_id: str, slot_index: int
    ) -> MatchState:
        if self._state.round_state.phase != Phase.PLANNING:
            raise ValueError("Turn order can only be picked during the PLANNING phase.")
        queue = self._state.turn_order_picker_queue
        if not queue:
            raise ValueError("Waiting for all players to confirm planning first.")
        if queue[0] != country_id:
            raise ValueError(f"It is {queue[0]}'s turn to pick a turn-order slot.")
        if type(slot_index) is not int or not (0 <= slot_index < len(self._state.turn_order)):
            raise ValueError("Selected turn-order slot is out of range.")
        if self._state.turn_order[slot_index] is not None:
            raise ValueError("That turn-order slot is already occupied.")

        slots = list(self._state.turn_order)
        slots[slot_index] = country_id
        remaining = queue[1:]

        next_round_state = self._state.round_state
        next_order_states: dict[str, tuple[str, ...]] = dict(self._state.movement_order_states)
        next_turn_index = self._state.movement_turn_index
        next_units = self._state.units
        next_log = self._state.movement_log
        next_pending_carrier: tuple[tuple[str, str], ...] = ()
        if not remaining:
            next_round_state = next_round_state.advance(
                player_id,
                expected_round=next_round_state.round_number,
                expected_phase=Phase.PLANNING,
            )
            next_order_states = {
                cid: tuple("pending" for _ in self._state.planning_orders.get(cid, []))
                for cid in self._state.countries
            }
            next_units = {
                k: replace(u, strength=dict(u.strength), used=False)
                for k, u in self._state.units.items()
            }
            next_turn_index = _next_active_movement_index(tuple(slots), next_order_states, 0)
            next_log = ()
            if next_turn_index >= len(slots):
                next_round_state = next_round_state.advance(
                    player_id,
                    expected_round=next_round_state.round_number,
                    expected_phase=Phase.MOVEMENT,
                )
                next_pending_carrier = _pending_carrier_fleets(next_units)
                if not next_pending_carrier:
                    next_round_state = next_round_state.advance(
                        player_id,
                        expected_round=next_round_state.round_number,
                        expected_phase=Phase.CARRIER_AIRCRAFT,
                    )

        next_confs = (
            self._auto_carrier_confirmations(next_round_state.phase, next_pending_carrier)
            if next_round_state.phase == Phase.CARRIER_AIRCRAFT
            else self._state.phase_confirmations
        )
        next_tiles = (
            _update_conflict_markers(
                self._state.tiles,
                next_units,
                self._state.countries,
                pact_active=self._state.pact_active,
            )
            if next_round_state.phase == Phase.COMBAT
            else self._state.tiles
        )

        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=next_round_state,
            turn_order_picker_queue=remaining,
            turn_order=tuple(slots),
            tiles=next_tiles,
            units=next_units,
            movement_order_states=next_order_states,
            movement_turn_index=next_turn_index,
            movement_log=next_log,
            carrier_pending_fleets=next_pending_carrier,
            phase_confirmations=next_confs,
        )
        return self._state

    def deduct_country_resources(
        self, country_id: str, deltas: Mapping[str, int]
    ) -> MatchState:
        country = self._state.countries.get(country_id)
        if country is None:
            raise ValueError(f"Unknown country {country_id!r}.")
        sp = country.stockpile
        next_stockpile = Resources(
            oil=max(0, sp.oil - max(0, int(deltas.get("oil", 0)))),
            iron=max(0, sp.iron - max(0, int(deltas.get("iron", 0)))),
            osr=max(0, sp.osr - max(0, int(deltas.get("osr", 0)))),
        )
        next_countries = dict(self._state.countries)
        next_countries[country_id] = replace(country, stockpile=next_stockpile)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
        )
        return self._state

    def destroy_tile_infrastructure(self, tile_id: str) -> MatchState:
        tile = self._state.tiles.get(tile_id)
        if tile is None:
            raise ValueError(f"Unknown tile {tile_id!r}.")
        next_tiles = dict(self._state.tiles)
        next_tiles[tile_id] = replace(tile, railway_usable=False, port_usable=False)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            tiles=next_tiles,
        )
        return self._state

    def destroy_pending_deployment(
        self, country_id: str, tile_id: str, troop: str = ""
    ) -> MatchState:
        next_deps = {
            cid: {tid: dict(u_d) for tid, u_d in t_map.items()}
            for cid, t_map in self._state.pending_deployments.items()
        }
        c_deps = next_deps.get(country_id, {})
        t_deps = c_deps.get(tile_id, {})
        if not t_deps:
            return self._state
        target_troop = troop if (troop and t_deps.get(troop, 0) > 0) else next((k for k, v in t_deps.items() if v > 0), "")
        if target_troop:
            t_deps[target_troop] -= 1
            if t_deps[target_troop] <= 0:
                t_deps.pop(target_troop, None)
            if not t_deps:
                c_deps.pop(tile_id, None)
            if not c_deps:
                next_deps.pop(country_id, None)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            pending_deployments=next_deps,
        )
        return self._state

    def _sweep_unguarded_transports(
        self,
        sea_tile_id: str,
        next_units: dict[tuple[str, str], object],
        next_countries: dict[str, object],
        next_casualties: dict[str, dict[str, int]],
    ) -> None:
        pact = self._state.pact_active
        on_tile = [
            (key, u)
            for key, u in next_units.items()
            if u.tile_id == sea_tile_id and sum(u.strength.values()) > 0
        ]
        transports = [(key, u) for key, u in on_tile if u.unit_type == UnitType.ARMY]
        if not transports:
            return
        for (cid, uid), u in transports:
            has_enemy_air = any(
                ou.unit_type == UnitType.AIR_FORCE and _are_enemies(cid, ocid, pact_active=pact)
                for (ocid, _), ou in on_tile
            )
            has_enemy_navy = any(
                ou.unit_type == UnitType.NAVY and _are_enemies(cid, ocid, pact_active=pact)
                for (ocid, _), ou in on_tile
            )
            if not has_enemy_air and not has_enemy_navy:
                continue
            has_non_sub_guard = any(
                (
                    ou.unit_type == UnitType.AIR_FORCE
                    or (
                        ou.unit_type == UnitType.NAVY
                        and (
                            ou.strength.get("BB", 0) > 0
                            or ou.strength.get("CV", 0) > 0
                            or ou.strength.get("CR", 0) > 0
                        )
                    )
                )
                and not _are_enemies(cid, ocid, pact_active=pact)
                for (ocid, _), ou in on_tile
            )
            has_sub_guard = any(
                ou.unit_type == UnitType.NAVY
                and ou.strength.get("SS", 0) > 0
                and not _are_enemies(cid, ocid, pact_active=pact)
                for (ocid, _), ou in on_tile
            )
            guarded = has_non_sub_guard or (has_sub_guard and not has_enemy_air)
            if not guarded:
                c_cas = next_casualties.setdefault(cid, {})
                for troop, cnt in u.strength.items():
                    if cnt > 0:
                        c_cas[troop] = c_cas.get(troop, 0) + cnt
                next_units.pop((cid, uid), None)
                c_obj = next_countries.get(cid)
                if c_obj is not None:
                    next_countries[cid] = replace(
                        c_obj,
                        unit_ids=[x for x in c_obj.unit_ids if x != uid],
                    )

    def resolve_tile_battle(
        self, tile_id: str, surviving_units: list[dict]
    ) -> MatchState:
        tile = self._state.tiles.get(tile_id)
        if tile is None:
            raise ValueError(f"Unknown tile {tile_id!r}.")

        surviving_map: dict[tuple[str, str], dict[str, int]] = {}
        for entry in surviving_units:
            cid = str(entry.get("country_id", ""))
            uid = str(entry.get("unit_id", ""))
            raw_str = entry.get("strength", {})
            if cid and uid and isinstance(raw_str, Mapping):
                cleaned = {
                    str(k): int(v)
                    for k, v in raw_str.items()
                    if int(v) > 0
                }
                surviving_map[(cid, uid)] = cleaned

        neutral_def_set = set(self._state.round_neutral_defense_units)
        next_units = {}
        removed_by_country: dict[str, set[str]] = {}
        next_casualties = {
            cid: dict(c_map) for cid, c_map in self._state.round_casualties.items()
        }
        for key, unit in self._state.units.items():
            cid, uid = key
            if unit.tile_id != tile_id or (tile.is_sea and unit.unit_type == UnitType.ARMY):
                next_units[key] = unit
                continue
            new_strength = surviving_map.get(key, {})
            if key not in neutral_def_set:
                for troop, old_cnt in unit.strength.items():
                    lost = max(0, int(old_cnt) - int(new_strength.get(troop, 0)))
                    if lost > 0:
                        c_cas = next_casualties.setdefault(cid, {})
                        c_cas[troop] = c_cas.get(troop, 0) + lost
            if sum(new_strength.values()) > 0:
                next_units[key] = replace(
                    unit,
                    strength=new_strength,
                    used=(True if unit.unit_type == UnitType.AIR_FORCE else unit.used),
                )
            else:
                removed_by_country.setdefault(cid, set()).add(uid)

        next_countries = dict(self._state.countries)
        for cid, removed_ids in removed_by_country.items():
            country = next_countries.get(cid)
            if country is not None:
                next_countries[cid] = replace(
                    country,
                    unit_ids=[u for u in country.unit_ids if u not in removed_ids],
                )

        if tile.is_sea:
            self._sweep_unguarded_transports(
                tile_id, next_units, next_countries, next_casualties
            )

        present = list({
            cid
            for (cid, _), u in next_units.items()
            if u.tile_id == tile_id and sum(u.strength.values()) > 0
        })
        has_conflict = any(
            _are_enemies(present[i], present[j], pact_active=self._state.pact_active)
            for i in range(len(present))
            for j in range(i + 1, len(present))
        )
        army_present = list({
            cid
            for (cid, _), u in next_units.items()
            if u.tile_id == tile_id
            and u.unit_type == UnitType.ARMY
            and sum(u.strength.values()) > 0
        })
        next_lost_vp = dict(self._state.round_lost_tile_vp)
        next_deps = {
            cid: {tid: dict(u_d) for tid, u_d in t_map.items()}
            for cid, t_map in self._state.pending_deployments.items()
        }
        next_pact_active = self._state.pact_active
        if not tile.is_sea and not has_conflict and army_present:
            current_owner = next(
                (cid for cid, c in next_countries.items() if tile_id in c.tile_ids),
                None,
            )
            if current_owner not in army_present:
                orig_cid = tile.original_country_id
                orig_obj = next_countries.get(orig_cid) if orig_cid else None
                can_restore_orig = (
                    orig_cid is not None
                    and orig_obj is not None
                    and not orig_obj.is_collapsed
                    and orig_obj.status != CountryStatus.MASS_DESERTIONS
                    and not _are_enemies(orig_cid, army_present[0])
                )
                if can_restore_orig:
                    new_owner = orig_cid
                elif orig_cid in army_present:
                    new_owner = orig_cid
                else:
                    new_owner = army_present[0]

                for cid, country in list(next_countries.items()):
                    if cid != new_owner and tile_id in country.tile_ids:
                        next_countries[cid] = replace(
                            country,
                            tile_ids=[t for t in country.tile_ids if t != tile_id],
                        )
                # Capture pending units under construction on this tile (China cannot capture Air/Naval)
                captured_deps: dict[str, int] = {}
                for cid in list(next_deps.keys()):
                    if cid != new_owner and tile_id in next_deps[cid]:
                        c_tdeps = next_deps[cid].pop(tile_id, {})
                        for tr, cnt in c_tdeps.items():
                            if new_owner == "CHN" and tr in ("ftr", "bmr", "BB", "CV", "CR", "SS"):
                                continue
                            captured_deps[tr] = captured_deps.get(tr, 0) + cnt
                if captured_deps:
                    owner_deps = next_deps.setdefault(new_owner, {})
                    t_d = owner_deps.setdefault(tile_id, {})
                    for tr, cnt in captured_deps.items():
                        t_d[tr] = t_d.get(tr, 0) + cnt

                is_neutral_tile = tile_id.startswith("N") or current_owner is None
                pact_no_medal = (
                    self._state.pact_broken_round == self._state.round_state.round_number
                    and new_owner == self._state.pact_broken_by
                    and current_owner in ("SOV", "JPN")
                )
                medal_gain = 0 if (is_neutral_tile or pact_no_medal) else (3 if tile.is_capital else 1)

                owner_obj = next_countries.get(new_owner)
                if owner_obj is not None and tile_id not in owner_obj.tile_ids:
                    next_countries[new_owner] = replace(
                        owner_obj,
                        tile_ids=[*owner_obj.tile_ids, tile_id],
                        medals=owner_obj.medals + medal_gain,
                    )
                if current_owner is not None and tile.victory_points > 0:
                    next_lost_vp[current_owner] = next_lost_vp.get(current_owner, 0) + tile.victory_points
                if tile_id in ("R1", "G1"):
                    next_pact_active = False

        next_tiles = dict(self._state.tiles)
        next_tiles[tile_id] = replace(
            tile,
            in_conflict=has_conflict,
            conflict_flipped=has_conflict,
        )

        winner, win_reason = _check_victory(
            self._state.scenario_id, next_countries, next_units
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            tiles=next_tiles,
            units=next_units,
            pending_deployments=next_deps,
            round_casualties=next_casualties,
            round_lost_tile_vp=next_lost_vp,
            pact_active=next_pact_active,
            game_winner=winner or self._state.game_winner,
            game_over_reason=win_reason or self._state.game_over_reason,
        )
        return self._state

    def append_battle_report(self, report: dict) -> MatchState:
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            battle_reports=(*self._state.battle_reports, dict(report)),
        )
        return self._state

    def execute_sea_raid(self, sea_tile_id: str) -> MatchState:
        if self._state.round_state.phase != Phase.COMBAT:
            raise ValueError("Sea raids can only be executed during COMBAT phase.")
        pending = self._state._compute_pending_sea_raids()
        raid = next((r for r in pending if r["sea_tile_id"] == sea_tile_id), None)
        if raid is None:
            raise ValueError(f"No pending sea raid on {sea_tile_id!r}.")

        faces = (
            ["yellow"] * 4
            + ["blue"] * 3
            + ["green"] * 2
            + ["red"]
            + ["white"]
            + ["black"]
        )
        rolled = {"yellow": 0, "blue": 0, "green": 0, "red": 0, "white": 0, "black": 0}
        for _ in range(int(raid["dice_count"])):
            rolled[choice(faces)] += 1

        rem_oil = rolled["red"]
        rem_iron = rolled["blue"]
        rem_osr = rolled["yellow"]
        next_countries = dict(self._state.countries)
        losses_by_owner: dict[str, dict[str, int]] = {}

        for tgt in raid["targets"]:
            owner = str(tgt["owner"])
            res = tgt["resources"]
            country = next_countries.get(owner)
            if country is None:
                continue
            sp = country.stockpile
            loss_oil = min(rem_oil, int(res["oil"]), sp.oil)
            loss_iron = min(rem_iron, int(res["iron"]), sp.iron)
            loss_osr = min(rem_osr, int(res["osr"]), sp.osr)
            rem_oil -= loss_oil
            rem_iron -= loss_iron
            rem_osr -= loss_osr
            if loss_oil + loss_iron + loss_osr > 0:
                next_countries[owner] = replace(
                    country,
                    stockpile=Resources(
                        oil=sp.oil - loss_oil,
                        iron=sp.iron - loss_iron,
                        osr=sp.osr - loss_osr,
                    ),
                )
                lo = losses_by_owner.setdefault(owner, {"oil": 0, "iron": 0, "osr": 0})
                lo["oil"] += loss_oil
                lo["iron"] += loss_iron
                lo["osr"] += loss_osr

        roll_str = " ".join(
            f"{lbl}{rolled[c]}"
            for c, lbl in (("yellow", "黄"), ("blue", "蓝"), ("green", "绿"), ("red", "红"), ("white", "白"), ("black", "黑"))
            if rolled[c] > 0
        ) or "无"
        loss_parts = [
            f"{cid}[-{d['oil']}油 -{d['iron']}钢 -{d['osr']}民]"
            for cid, d in losses_by_owner.items()
        ]
        summary = f"投 {raid['dice_count']} 骰 [{roll_str}] → " + ("，".join(loss_parts) if loss_parts else "无资源损失")
        report = {"tile_id": sea_tile_id, "stage": "袭击", "summary": summary}
        total_losses = {
            "oil": sum(d["oil"] for d in losses_by_owner.values()),
            "iron": sum(d["iron"] for d in losses_by_owner.values()),
            "osr": sum(d["osr"] for d in losses_by_owner.values()),
        }
        completed_entry = {
            "sea_tile_id": sea_tile_id,
            "raider_countries": list(raid.get("raider_countries", [])),
            "target_countries": list(raid.get("target_countries", [])),
            "dice_count": int(raid["dice_count"]),
            "targets": list(raid["targets"]),
            "losses_by_owner": losses_by_owner,
            "total_losses": total_losses,
        }

        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            raided_sea_tiles=(*self._state.raided_sea_tiles, sea_tile_id),
            completed_sea_raids=(*self._state.completed_sea_raids, completed_entry),
            battle_reports=(*self._state.battle_reports, report),
        )
        return self._state

    def finish_combat_phase(
        self, player_id: str, country_id: str | None = None
    ) -> MatchState:
        if self._state.round_state.phase != Phase.COMBAT:
            raise ValueError("Not in COMBAT phase.")
        if any(t.in_conflict and not t.conflict_flipped for t in self._state.tiles.values()):
            raise ValueError("Resolve all active conflicts before entering Refit & Deploy.")
        if self._state._compute_pending_sea_raids():
            raise ValueError("Execute all pending port/convoy raids before entering Refit & Deploy.")
        if country_id is not None:
            return self._toggle_phase_confirmation(
                country_id,
                Phase.COMBAT,
                lambda: self._execute_finish_combat_phase(player_id),
            )
        return self._execute_finish_combat_phase(player_id)

    def _execute_finish_combat_phase(self, player_id: str) -> MatchState:
        next_round = self._state.round_state.advance(
            player_id,
            expected_round=self._state.round_state.round_number,
            expected_phase=Phase.COMBAT,
        )
        next_countries, next_units = _eliminate_stranded_air_units(
            self._state.countries,
            self._state.tiles,
            self._state.units,
        )
        neutral_def_set = set(self._state.round_neutral_defense_units)
        next_casualties = {
            cid: dict(c_map) for cid, c_map in self._state.round_casualties.items()
        }
        for (cid, uid), u in self._state.units.items():
            if (cid, uid) not in next_units and not u.is_carrier_air and (cid, uid) not in neutral_def_set:
                c_cas = next_casualties.setdefault(cid, {})
                for troop, cnt in u.strength.items():
                    if cnt > 0:
                        c_cas[troop] = c_cas.get(troop, 0) + cnt
        for tid, tile in self._state.tiles.items():
            if tile.is_sea:
                self._sweep_unguarded_transports(
                    tid, next_units, next_countries, next_casualties
                )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=next_round,
            countries=next_countries,
            units=next_units,
            round_casualties=next_casualties,
            raided_sea_tiles=(),
            completed_sea_raids=(),
            phase_confirmations=(),
        )
        return self._state

    def land_air_unit(
        self, country_id: str, unit_id: str, to_tile_id: str
    ) -> MatchState:
        next_units = _land_air_unit(
            self._state.round_state,
            self._state.countries,
            self._state.tiles,
            self._state.units,
            country_id,
            unit_id,
            to_tile_id,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            units=next_units,
        )
        return self._state

    def merge_units(
        self, country_id: str, source_unit_id: str, target_unit_id: str
    ) -> MatchState:
        if self._state.round_state.phase == Phase.PLANNING and (
            self._state.turn_order_picker_queue or country_id in self._state.planning_bids
        ):
            raise ValueError("Cannot reorganize units after planning is confirmed.")
        next_countries, next_units = _merge_units(
            self._state.round_state,
            self._state.countries,
            self._state.units,
            country_id,
            source_unit_id,
            target_unit_id,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            units=next_units,
        )
        return self._state

    def split_unit(
        self, country_id: str, source_unit_id: str, split_strength: Mapping[str, int]
    ) -> MatchState:
        if self._state.round_state.phase == Phase.PLANNING and (
            self._state.turn_order_picker_queue or country_id in self._state.planning_bids
        ):
            raise ValueError("Cannot reorganize units after planning is confirmed.")
        next_countries, next_units = _split_unit(
            self._state.round_state,
            self._state.countries,
            self._state.units,
            country_id,
            source_unit_id,
            split_strength,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            units=next_units,
        )
        return self._state

    def finish_refit_phase(
        self, player_id: str, country_id: str | None = None
    ) -> MatchState:
        if country_id is not None:
            if any(sum(u_d.values()) > 0 for u_d in self._state.pending_deployments.get(country_id, {}).values()):
                raise ValueError("Deploy all pending units on tiles before confirming.")
            return self._toggle_phase_confirmation(
                country_id,
                Phase.REFIT_DEPLOY,
                lambda: self._execute_finish_refit_phase(player_id),
            )
        return self._execute_finish_refit_phase(player_id)

    def deploy_create_unit(
        self, country_id: str, tile_id: str, deploy_strength: Mapping[str, int]
    ) -> MatchState:
        next_countries, next_units, next_deps = _deploy_create_unit(
            self._state.round_state,
            self._state.countries,
            self._state.units,
            self._state.pending_deployments,
            country_id,
            tile_id,
            deploy_strength,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            units=next_units,
            pending_deployments=next_deps,
        )
        return self._state

    def deploy_add_to_unit(
        self,
        country_id: str,
        tile_id: str,
        target_unit_id: str,
        deploy_strength: Mapping[str, int],
    ) -> MatchState:
        next_units, next_deps = _deploy_add_to_unit(
            self._state.round_state,
            self._state.units,
            self._state.pending_deployments,
            country_id,
            tile_id,
            target_unit_id,
            deploy_strength,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            units=next_units,
            pending_deployments=next_deps,
        )
        return self._state

    def _execute_finish_refit_phase(self, player_id: str) -> MatchState:
        next_round, next_units = _finish_refit_phase(
            self._state.round_state,
            self._state.units,
            player_id,
        )
        next_countries = _apply_morale_pressures(
            self._state.countries,
            self._state.round_casualties,
            self._state.round_lost_tile_vp,
            self._state.round_extra_stress,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=next_round,
            countries=next_countries,
            units=next_units,
            round_casualties={},
            round_lost_tile_vp={},
            round_extra_stress={},
            round_neutral_defense_units=(),
            phase_confirmations=(),
        )
        return self._state

    def spend_medal_reduce_stress(self, country_id: str, count: int = 1) -> MatchState:
        next_countries = _spend_medal_reduce_stress(
            self._state.round_state,
            self._state.countries,
            country_id,
            count=count,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
        )
        return self._state

    def destroy_tile_infrastructure(self, tile_id: str) -> MatchState:
        tile = self._state.tiles.get(tile_id)
        if tile is None:
            raise ValueError(f"Unknown tile {tile_id!r}.")
        next_tiles = dict(self._state.tiles)
        next_tiles[tile_id] = replace(tile, railway_usable=False, port_usable=False)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            tiles=next_tiles,
        )
        return self._state

    def destroy_pending_deployment(
        self, country_id: str, tile_id: str, troop: str = ""
    ) -> MatchState:
        next_deps = {
            cid: {tid: dict(u_d) for tid, u_d in t_map.items()}
            for cid, t_map in self._state.pending_deployments.items()
        }
        c_deps = next_deps.get(country_id, {})
        t_deps = c_deps.get(tile_id, {})
        if not t_deps:
            return self._state
        target_troop = troop if (troop and t_deps.get(troop, 0) > 0) else next((k for k, v in t_deps.items() if v > 0), "")
        if target_troop:
            t_deps[target_troop] -= 1
            if t_deps[target_troop] <= 0:
                t_deps.pop(target_troop, None)
            if not t_deps:
                c_deps.pop(tile_id, None)
            if not c_deps:
                next_deps.pop(country_id, None)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            pending_deployments=next_deps,
        )
        return self._state

    def spend_medals_reduce_status(self, country_id: str) -> MatchState:
        next_countries = _spend_medals_reduce_status(
            self._state.round_state,
            self._state.countries,
            country_id,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
        )
        return self._state

    def destroy_tile_infrastructure(self, tile_id: str) -> MatchState:
        tile = self._state.tiles.get(tile_id)
        if tile is None:
            raise ValueError(f"Unknown tile {tile_id!r}.")
        next_tiles = dict(self._state.tiles)
        next_tiles[tile_id] = replace(tile, railway_usable=False, port_usable=False)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            tiles=next_tiles,
        )
        return self._state

    def destroy_pending_deployment(
        self, country_id: str, tile_id: str, troop: str = ""
    ) -> MatchState:
        next_deps = {
            cid: {tid: dict(u_d) for tid, u_d in t_map.items()}
            for cid, t_map in self._state.pending_deployments.items()
        }
        c_deps = next_deps.get(country_id, {})
        t_deps = c_deps.get(tile_id, {})
        if not t_deps:
            return self._state
        target_troop = troop if (troop and t_deps.get(troop, 0) > 0) else next((k for k, v in t_deps.items() if v > 0), "")
        if target_troop:
            t_deps[target_troop] -= 1
            if t_deps[target_troop] <= 0:
                t_deps.pop(target_troop, None)
            if not t_deps:
                c_deps.pop(tile_id, None)
            if not c_deps:
                next_deps.pop(country_id, None)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            pending_deployments=next_deps,
        )
        return self._state

    def resolve_morale(
        self, player_id: str, country_id: str | None = None
    ) -> MatchState:
        if country_id is not None:
            return self._toggle_phase_confirmation(
                country_id,
                Phase.MORALE,
                lambda: self._execute_resolve_morale(player_id),
            )
        return self._execute_resolve_morale(player_id)

    def _execute_resolve_morale(self, player_id: str) -> MatchState:
        rolled_countries = _resolve_morale(self._state.countries, self._state.units)
        next_countries, next_tiles, pending_discard, pending_desertion = _apply_status_penalties(
            rolled_countries,
            self._state.tiles,
            self._state.units,
        )
        if pending_discard or pending_desertion:
            self._state = replace(
                self._state,
                version=self._state.version + 1,
                countries=next_countries,
                tiles=next_tiles,
                morale_resolving_penalties=True,
                pending_resource_discard=pending_discard,
                pending_desertions=pending_desertion,
                phase_confirmations=(),
            )
            return self._state
        next_round = self._state.round_state.advance(
            player_id,
            expected_round=self._state.round_state.round_number,
            expected_phase=Phase.MORALE,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=next_round,
            countries=next_countries,
            tiles=next_tiles,
            morale_resolving_penalties=False,
            pending_resource_discard={},
            pending_desertions={},
            phase_confirmations=(),
        )
        return self._state

    def discard_morale_resources(
        self, country_id: str, payment: Mapping[str, int]
    ) -> MatchState:
        next_countries, next_pending = _discard_morale_resources(
            self._state.round_state,
            self._state.countries,
            self._state.pending_resource_discard,
            country_id,
            payment,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            pending_resource_discard=next_pending,
        )
        return self._state

    def desert_morale_troop(
        self, country_id: str, unit_id: str, troop: str, count: int = 1
    ) -> MatchState:
        next_countries, next_units, next_pending = _desert_morale_troop(
            self._state.round_state,
            self._state.countries,
            self._state.units,
            self._state.pending_desertions,
            country_id,
            unit_id,
            troop,
            count,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            units=next_units,
            pending_desertions=next_pending,
        )
        return self._state

    def finish_morale_penalties(
        self, player_id: str, country_id: str | None = None
    ) -> MatchState:
        if country_id is not None:
            if (
                int(self._state.pending_resource_discard.get(country_id, 0)) > 0
                or int(self._state.pending_desertions.get(country_id, 0)) > 0
            ):
                raise ValueError("Resolve all status penalties for this country first.")
            return self._toggle_phase_confirmation(
                country_id,
                Phase.MORALE,
                lambda: self._execute_finish_morale_penalties(player_id),
            )
        return self._execute_finish_morale_penalties(player_id)

    def _execute_finish_morale_penalties(self, player_id: str) -> MatchState:
        if self._state.pending_resource_discard or self._state.pending_desertions:
            raise ValueError("All countries must finish resolving status penalties.")
        next_round = self._state.round_state.advance(
            player_id,
            expected_round=self._state.round_state.round_number,
            expected_phase=Phase.MORALE,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=next_round,
            morale_resolving_penalties=False,
            phase_confirmations=(),
        )
        return self._state

    def submit_production(
        self,
        player_id: str,
        country_id: str,
        unit_counts: Mapping[str, int],
        relief_count: int = 0,
        relief_payment: Mapping[str, int] | None = None,
    ) -> MatchState:
        if self._state.round_state.phase != Phase.PRODUCTION:
            raise ValueError("Production can only be submitted during PRODUCTION phase.")
        country = self._state.countries.get(country_id)
        if country is None:
            raise ValueError(f"Unknown country {country_id!r}.")
        payment = dict(relief_payment or {})
        _, cleaned_units = _validate_production_order(
            country, unit_counts, relief_count, payment
        )
        next_orders = dict(self._state.production_orders)
        next_orders[country_id] = {
            "units": cleaned_units,
            "relief_count": int(relief_count),
            "relief_payment": {
                "oil": max(0, int(payment.get("oil", 0))),
                "iron": max(0, int(payment.get("iron", 0))),
                "osr": max(0, int(payment.get("osr", 0))),
            },
        }
        confirmed = list(self._state.phase_confirmations)
        if country_id not in confirmed:
            confirmed.append(country_id)

        if set(confirmed) == set(self._state.countries):
            return self._execute_production_and_next_round(player_id, next_orders)

        self._state = replace(
            self._state,
            version=self._state.version + 1,
            production_orders=next_orders,
            phase_confirmations=tuple(confirmed),
        )
        return self._state

    def cancel_production(self, country_id: str) -> MatchState:
        if self._state.round_state.phase != Phase.PRODUCTION:
            raise ValueError("Production can only be cancelled during PRODUCTION phase.")
        confirmed = [c for c in self._state.phase_confirmations if c != country_id]
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            phase_confirmations=tuple(confirmed),
        )
        return self._state

    def execute_trade(
        self, country_id: str, neutral_tile_id: str, give_resource: str
    ) -> MatchState:
        if self._state.production_assigning:
            raise ValueError("Trade must be declared before production assignment.")
        next_countries, next_traded = _execute_trade(
            self._state.round_state,
            self._state.countries,
            self._state.tiles,
            self._state.units,
            self._state.round_traded_countries,
            country_id,
            neutral_tile_id,
            give_resource,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            round_traded_countries=next_traded,
        )
        return self._state

    def _execute_production_and_next_round(
        self, player_id: str, production_orders: Mapping[str, Mapping]
    ) -> MatchState:
        next_round, next_countries, produced = _apply_production_orders(
            self._state.round_state,
            self._state.countries,
            production_orders,
            player_id,
        )
        if any(sum(u_map.values()) > 0 for u_map in produced.values()):
            self._state = replace(
                self._state,
                version=self._state.version + 1,
                countries=next_countries,
                production_orders={},
                production_assigning=True,
                production_pool=produced,
                phase_confirmations=(),
            )
            return self._state
        return self._advance_from_production_to_next_round(
            player_id, next_round, next_countries
        )

    def assign_production_unit(
        self, country_id: str, tile_id: str, troop: str, count: int = 1
    ) -> MatchState:
        next_pool, next_deps = _assign_production_unit(
            self._state.round_state,
            self._state.countries,
            self._state.tiles,
            self._state.production_pool,
            self._state.pending_deployments,
            country_id,
            tile_id,
            troop,
            count,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            production_pool=next_pool,
            pending_deployments=next_deps,
        )
        return self._state

    def unassign_production_unit(
        self, country_id: str, tile_id: str, troop: str, count: int = 1
    ) -> MatchState:
        next_pool, next_deps = _unassign_production_unit(
            self._state.round_state,
            self._state.production_pool,
            self._state.pending_deployments,
            country_id,
            tile_id,
            troop,
            count,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            production_pool=next_pool,
            pending_deployments=next_deps,
        )
        return self._state

    def finish_production_assignment(
        self, player_id: str, country_id: str | None = None
    ) -> MatchState:
        if country_id is not None:
            if sum(self._state.production_pool.get(country_id, {}).values()) > 0:
                raise ValueError("Assign all newly produced units to tiles first.")
            return self._toggle_phase_confirmation(
                country_id,
                Phase.PRODUCTION,
                lambda: self._execute_finish_production_assignment(player_id),
            )
        return self._execute_finish_production_assignment(player_id)

    def _execute_finish_production_assignment(self, player_id: str) -> MatchState:
        next_round = self._state.round_state.advance(
            player_id,
            expected_round=self._state.round_state.round_number,
            expected_phase=Phase.PRODUCTION,
        )
        return self._advance_from_production_to_next_round(
            player_id, next_round, self._state.countries
        )

    def _advance_from_production_to_next_round(
        self, player_id: str, next_round: Phase | object, next_countries: Mapping
    ) -> MatchState:
        collapsed_countries = _check_collapsed_nations(
            next_countries,
            self._state.tiles,
            self._state.units,
            self._state.turn_order,
        )
        winner, win_reason = _check_victory(
            self._state.scenario_id, collapsed_countries, self._state.units
        )
        # Automatically settle economy for the newly started round so it advances to PLANNING.
        econ_res = _settle_economy(
            next_round,
            collapsed_countries,
            self._state.tiles,
            player_id,
            expected_round=next_round.round_number,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=econ_res.round_state,
            countries=econ_res.countries,
            production_orders={},
            production_assigning=False,
            production_pool={},
            round_traded_countries=(),
            phase_confirmations=(),
            planning_bids={},
            planning_orders={},
            turn_order_picker_queue=(),
            turn_order=(),
            movement_order_states={},
            movement_turn_index=0,
            game_winner=winner or self._state.game_winner,
            game_over_reason=win_reason or self._state.game_over_reason,
        )
        return self._state

    def break_soviet_japanese_pact(self, country_id: str) -> MatchState:
        if not self._state.pact_active:
            raise ValueError("Soviet-Japanese Pact is not active.")
        if self._state.round_state.phase in (Phase.MORALE, Phase.PRODUCTION):
            raise ValueError("Pact cannot be broken during MORALE or PRODUCTION phase.")
        if country_id not in ("SOV", "JPN"):
            raise ValueError("Only SOV or JPN can break the Soviet-Japanese Pact.")
        next_countries = dict(self._state.countries)
        c_obj = next_countries[country_id]
        next_countries[country_id] = replace(c_obj, stress=c_obj.stress + 6)
        next_tiles = _update_conflict_markers(
            self._state.tiles,
            self._state.units,
            next_countries,
            pact_active=False,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            tiles=next_tiles,
            pact_active=False,
            pact_broken_by=country_id,
            pact_broken_round=self._state.round_state.round_number,
        )
        return self._state

    def combat_open_session(self, tile_id: str) -> MatchState:
        if self._state.round_state.phase != Phase.COMBAT:
            raise ValueError("Combat sessions can only be opened during COMBAT phase.")
        tile = self._state.tiles.get(tile_id)
        if tile is None or not tile.in_conflict or tile.conflict_flipped:
            raise ValueError(f"Tile {tile_id!r} has no active conflict.")
        if tile_id in self._state.combat_sessions:
            return self._state
        session = _open_combat_session(tile_id, tile, self._state.units)
        next_sessions = dict(self._state.combat_sessions)
        next_sessions[tile_id] = session
        self._state = replace(
            self._state, version=self._state.version + 1, combat_sessions=next_sessions
        )
        return self._state

    def combat_set_stance(
        self, country_id: str, tile_id: str, updates: list[dict]
    ) -> MatchState:
        session = self._state.combat_sessions.get(tile_id)
        if session is None:
            raise ValueError(f"No active combat session on {tile_id!r}.")
        next_session = _set_combat_stances(session, country_id, updates)
        next_sessions = dict(self._state.combat_sessions)
        next_sessions[tile_id] = next_session
        self._state = replace(
            self._state, version=self._state.version + 1, combat_sessions=next_sessions
        )
        return self._state

    def combat_confirm(
        self, country_id: str, tile_id: str, confirmed: bool = True
    ) -> MatchState:
        session = self._state.combat_sessions.get(tile_id)
        if session is None:
            raise ValueError(f"No active combat session on {tile_id!r}.")
        next_session = _confirm_combat_session(session, country_id, confirmed)
        next_sessions = dict(self._state.combat_sessions)
        next_sessions[tile_id] = next_session
        self._state = replace(
            self._state, version=self._state.version + 1, combat_sessions=next_sessions
        )
        return self._state

    def combat_roll_or_advance(self, tile_id: str) -> MatchState:
        session = self._state.combat_sessions.get(tile_id)
        if session is None:
            raise ValueError(f"No active combat session on {tile_id!r}.")
        next_session, next_countries, next_tiles = _roll_or_advance_combat(
            session, self._state.countries, self._state.tiles
        )
        next_sessions = dict(self._state.combat_sessions)
        next_sessions[tile_id] = next_session
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            tiles=next_tiles,
            combat_sessions=next_sessions,
        )
        return self._state

    def combat_assign_hit(
        self, country_id: str, tile_id: str, color: str, troop: str, stance: str
    ) -> MatchState:
        session = self._state.combat_sessions.get(tile_id)
        if session is None:
            raise ValueError(f"No active combat session on {tile_id!r}.")
        next_session = _assign_combat_hit(session, country_id, color, troop, stance)
        next_sessions = dict(self._state.combat_sessions)
        next_sessions[tile_id] = next_session
        self._state = replace(
            self._state, version=self._state.version + 1, combat_sessions=next_sessions
        )
        return self._state

    def combat_repair_unit(
        self, country_id: str, tile_id: str, troop: str, stance: str, resource: str
    ) -> MatchState:
        session = self._state.combat_sessions.get(tile_id)
        if session is None:
            raise ValueError(f"No active combat session on {tile_id!r}.")
        next_session, next_countries = _repair_combat_unit(
            session,
            country_id,
            troop,
            stance,
            resource,
            self._state.countries,
            self._state.tiles,
        )
        next_sessions = dict(self._state.combat_sessions)
        next_sessions[tile_id] = next_session
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            countries=next_countries,
            combat_sessions=next_sessions,
        )
        return self._state

    def combat_finalize(self, tile_id: str) -> MatchState:
        session = self._state.combat_sessions.get(tile_id)
        if session is None:
            raise ValueError(f"No active combat session on {tile_id!r}.")
        if session["stage"] != "done":
            raise ValueError("Combat cannot be finalized before all stages finish.")
        surviving = _tally_surviving_units(session)
        next_sessions = dict(self._state.combat_sessions)
        next_sessions.pop(tile_id, None)
        self._state = replace(self._state, combat_sessions=next_sessions)
        return self.resolve_tile_battle(tile_id, surviving)
