from dataclasses import dataclass, field
from uuid import uuid4

from .economy import expected_country_income
from .models import (
    Country,
    Resources,
    Tile,
    Unit,
    UnitType,
    available_command_tokens,
    command_token_status,
)
from .movement import (
    ALLIED_COUNTRIES,
    AXIS_COUNTRIES,
    _required_pinned_troops,
    allied_restrictions,
    are_enemies,
)
from .phases import Phase, RoundState
from .refit import deployment_excess, valid_air_landing_tiles


def _resources_to_dict(resources: Resources) -> dict[str, int]:
    return {
        "oil": resources.oil,
        "iron": resources.iron,
        "osr": resources.osr,
    }


@dataclass(frozen=True)
class MatchState:
    version: int
    scenario_id: str
    round_state: RoundState
    countries: dict[str, Country]
    tiles: dict[str, Tile]
    units: dict[tuple[str, str], Unit]
    planning_bids: dict[str, int] = field(default_factory=dict)
    planning_orders: dict[str, list[dict]] = field(default_factory=dict)
    turn_order_picker_queue: tuple[str, ...] = ()
    turn_order: tuple[str | None, ...] = ()
    railways: dict[str, tuple[str, ...]] = field(default_factory=dict)
    movement_log: tuple[dict, ...] = ()
    # One round of targets and execution states, without orders or player data.
    previous_operations: dict[str, list[dict]] = field(default_factory=dict)
    movement_order_states: dict[str, tuple[str, ...]] = field(default_factory=dict)
    movement_turn_index: int = 0
    # (country, air unit, departure tile during refit or source fleet during dispatch)
    air_actions: tuple[tuple[str, str, str], ...] = ()
    carrier_pending_fleets: tuple[tuple[str, str], ...] = ()
    round_casualties: dict[str, dict[str, int]] = field(default_factory=dict)
    casualty_history: dict[str, dict[str, int]] = field(default_factory=dict)
    round_lost_tile_vp: dict[str, int] = field(default_factory=dict)
    morale_resolving_penalties: bool = False
    pending_resource_discard: dict[str, int] = field(default_factory=dict)
    pending_desertions: dict[str, int] = field(default_factory=dict)
    raided_sea_tiles: tuple[str, ...] = ()
    raided_sea_targets: tuple[str, ...] = ()
    combat_start_contested_sea_tiles: tuple[str, ...] = ()
    completed_sea_raids: tuple[dict, ...] = ()
    round_traded_countries: tuple[str, ...] = ()
    phase_confirmations: tuple[str, ...] = ()
    battle_reports: tuple[dict, ...] = ()
    production_orders: dict[str, dict] = field(default_factory=dict)
    production_assigning: bool = False
    production_pool: dict[str, dict[str, int]] = field(default_factory=dict)
    pending_deployments: dict[str, dict[str, dict[str, int]]] = field(default_factory=dict)
    neutral_choice: dict = field(default_factory=dict)
    pact_active: bool = False
    pact_broken_by: str | None = None
    pact_broken_round: int | None = None
    round_extra_stress: dict[str, int] = field(default_factory=dict)
    round_neutral_defense_units: tuple[tuple[str, str], ...] = ()
    morale_status_reduced_countries: tuple[str, ...] = ()
    game_winner: str | None = None
    game_over_reason: str = ""
    combat_sessions: dict[str, dict] = field(default_factory=dict)
    match_id: str = field(default_factory=lambda: uuid4().hex)
    mobilized_infantry: dict[str, str] = field(default_factory=dict)  # tile -> CHN command during assignment

    def casualty_totals(self) -> dict[str, int]:
        return {
            "axis": sum(sum(v.values()) for cid, v in self.round_casualties.items() if cid in AXIS_COUNTRIES),
            "allies": sum(sum(v.values()) for cid, v in self.round_casualties.items() if cid in ALLIED_COUNTRIES),
        }

    def allocation_actor(self, session: dict) -> str | None:
        participants = session.get("allocation_participants", [])
        if not participants:
            return None
        # Re-evaluate when a saved room is reassigned or a country is taken over.
        ranked = [cid for cid in self.turn_order if cid in participants]
        ranked.extend(cid for cid in participants if cid not in ranked)
        return next((cid for cid in ranked if not self.countries[cid].player_id.startswith("ai_")), ranked[0])

    def combat_snapshot(self, session: dict) -> dict:
        view = dict(session)
        if session.get("allocation_participants"):
            view["allocation_actor"] = self.allocation_actor(session)
        if session.get("stage") == "done" and session.get("is_sea"):
            from .combat_session import escaped_sub_options
            sub_opts = escaped_sub_options(
                session, self.countries, self.tiles, self.scenario_id, units=self.units
            )
            if sub_opts:
                view["escaped_sub_options"] = sub_opts
        return view

    def command_tokens_for(self, country_id: str) -> dict[str, dict[str, int]]:
        # Refit creation, splitting and disposal all check the surviving stacks
        # in self.units. Use the same count even when a neutral garrison survived.
        if self.round_state.phase == Phase.REFIT_DEPLOY:
            return command_token_status(country_id, self.units)
        return command_token_status(country_id, self.units, exclude_keys=set(self.round_neutral_defense_units))

    def to_snapshot(self, viewer_player_id: str | None = None) -> dict:
        owned_cids = (
            {cid for cid, c in self.countries.items() if c.player_id == viewer_player_id}
            if viewer_player_id is not None
            else set(self.countries.keys())
        )
        hide_planning = (
            viewer_player_id is not None
            and self.round_state.phase == Phase.PLANNING
            and not self.turn_order_picker_queue
        )
        hide_production = (
            viewer_player_id is not None
            and self.round_state.phase == Phase.PRODUCTION
            and not self.production_assigning
        )
        human_players = {
            c.player_id for c in self.countries.values() if not c.player_id.startswith("ai_")
        }
        return {
            "version": self.version,
            "scenario_id": self.scenario_id,
            "is_multiplayer": len(human_players) > 1,
            "round_number": self.round_state.round_number,
            "phase": self.round_state.phase.name,
            "phase_index": int(self.round_state.phase),
            "player_count": len(self.countries),
            "confirmed_countries": list(self.planning_bids.keys()),
            "planning_bids": {
                cid: bid
                for cid, bid in self.planning_bids.items()
                if not hide_planning or cid in owned_cids
            },
            "turn_order": list(self.turn_order),
            "pending_turn_order_country": (
                self.turn_order_picker_queue[0] if self.turn_order_picker_queue else None
            ),
            "planning_orders": {
                cid: (list(orders) if (not hide_planning or cid in owned_cids) else [])
                for cid, orders in self.planning_orders.items()
            },
            "movement_order_states": {
                cid: list(states) for cid, states in self.movement_order_states.items()
            },
            "active_movement_country": (
                self.turn_order[self.movement_turn_index]
                if self.round_state.phase.name == "MOVEMENT"
                and 0 <= self.movement_turn_index < len(self.turn_order)
                else None
            ),
            "movement_pin_info": self._compute_movement_pin_info(),
            "air_actions": [
                {"country_id": cid, "unit_id": uid, "origin": origin}
                for cid, uid, origin in self.air_actions
            ],
            "carrier_pending_fleets": [
                {"country_id": cid, "unit_id": uid}
                for cid, uid in self.carrier_pending_fleets
            ],
            "refit_pending_air": (
                [
                    {
                        "country_id": cid,
                        "unit_id": uid,
                        "tile_id": u.tile_id,
                        "valid_tiles": valid_air_landing_tiles(
                            u, cid, self.countries, self.tiles, self.units, pact_active=self.pact_active
                        ),
                    }
                    for (cid, uid), u in self.units.items()
                    if u.unit_type.value == "air_force"
                    and not u.is_carrier_air
                    and u.used
                    and sum(u.strength.values()) > 0
                ]
                if self.round_state.phase.name == "REFIT_DEPLOY"
                else []
            ),
            "conflict_tiles": [tid for tid, tile in self.tiles.items() if tile.in_conflict],
            "conflict_flipped_tiles": [
                tid for tid, tile in self.tiles.items() if tile.in_conflict and tile.conflict_flipped
            ],
            "round_casualties": {
                cid: dict(c_map) for cid, c_map in self.round_casualties.items()
            },
            "round_lost_tile_vp": dict(self.round_lost_tile_vp),
            "morale_resolving_penalties": self.morale_resolving_penalties,
            "morale_status_reduced_countries": list(self.morale_status_reduced_countries),
            "pending_resource_discard": dict(self.pending_resource_discard),
            "pending_desertions": dict(self.pending_desertions),
            "pending_sea_raids": self._compute_pending_sea_raids(viewer_player_id),
            "completed_sea_raids": self._filter_raids_for_viewer(
                self.completed_sea_raids, viewer_player_id
            ),
            "round_traded_countries": list(self.round_traded_countries),
            "available_trades": self._compute_available_trades(),
            "phase_confirmations": list(self.phase_confirmations),
            "battle_reports": list(self.battle_reports),
            "casualty_totals": {
                **self.casualty_history,
                **({str(self.round_state.round_number): self.casualty_totals()} if self.round_casualties else {}),
            },
            "production_orders": {
                cid: (dict(ord_d) if (not hide_production or cid in owned_cids) else {})
                for cid, ord_d in self.production_orders.items()
            },
            "combat_sessions": {
                tid: self.combat_snapshot(cs) for tid, cs in self.combat_sessions.items()
            },
            "production_assigning": self.production_assigning,
            "mobilized_infantry": {
                tid: self.units["CHN", uid].strength["inf"]
                for tid, uid in self.mobilized_infantry.items()
            },
            "production_pool": {
                cid: dict(p_d) for cid, p_d in self.production_pool.items()
            },
            "pending_deployments": {
                cid: {tid: dict(u_d) for tid, u_d in t_map.items()}
                for cid, t_map in self.pending_deployments.items()
            },
            "deployment_excess": {
                cid: {tid: excess for tid, troops in sites.items()
                      if (excess := deployment_excess(self.tiles.get(tid), troops))}
                for cid, sites in self.pending_deployments.items()
            },
            "tile_production_limits": {
                tid: tile.production_unit_limit
                for tid, tile in self.tiles.items()
                if tile.can_produce_units
            },
            "disabled_port_tiles": [
                tid for tid, tile in self.tiles.items() if tile.ports and not tile.port_usable
            ],
            "disabled_railway_tiles": [
                tid for tid, tile in self.tiles.items() if not tile.is_sea and not tile.railway_usable
            ],
            "bombed_tiles": {
                tid: tile.bomb_tokens for tid, tile in self.tiles.items() if tile.bomb_tokens > 0
            },
            "neutral_choice": {k: self.neutral_choice[k] for k in ("tile_id", "actor", "options")
                               if k in self.neutral_choice},
            "restricted_army_tiles": allied_restrictions(self.countries, self.tiles, self.units)[0],
            "pact_active": self.pact_active,
            "pact_broken_by": self.pact_broken_by,
            "game_winner": self.game_winner,
            "game_over_reason": self.game_over_reason,
            "movement_log": list(self.movement_log),
            "units": {
                f"{country_id}:{unit_id}": {
                    "country_id": country_id,
                    "id": unit.id,
                    "tile_id": unit.tile_id,
                    "unit_type": unit.unit_type.value,
                    "strength": dict(unit.strength),
                    "used": unit.used,
                    "is_carrier_air": unit.is_carrier_air,
                    "dived": unit.dived,
                }
                for (country_id, unit_id), unit in self.units.items()
            },
            "countries": {
                country_id: {
                    "player_id": country.player_id,
                    "status": country.status.value,
                    "income": _resources_to_dict(country.income),
                    "expected_income": _resources_to_dict(
                        expected_country_income(country, self.countries, self.tiles)
                    ),
                    "stockpile": _resources_to_dict(country.stockpile),
                    "tile_ids": list(country.tile_ids),
                    "unit_ids": list(country.unit_ids),
                    "pressure_limit": country.pressure_limit,
                    "stress": country.stress,
                    "medals": country.medals,
                    "max_planning_orders": country.max_planning_orders,
                    "can_gain_oil": country.can_gain_oil,
                    "is_collapsed": country.is_collapsed,
                    "command_tokens": self.command_tokens_for(country_id),
                }
                for country_id, country in self.countries.items()
            },
        }

    def _compute_movement_pin_info(self) -> dict[str, dict]:
        if self.round_state.phase != Phase.MOVEMENT:
            return {}
        if not (0 <= self.movement_turn_index < len(self.turn_order)):
            return {}
        active_cid = self.turn_order[self.movement_turn_index]
        if not active_cid:
            return {}
        orders = self.planning_orders.get(active_cid, [])
        states = self.movement_order_states.get(active_cid, ())
        info: dict[str, dict] = {}
        for idx, order in enumerate(orders):
            if idx < len(states) and states[idx] != "pending":
                continue
            uid = str(order.get("unit_id", ""))
            unit = self.units.get((active_cid, uid))
            if unit is None or unit.used:
                continue
            to_tid = str(order.get("to_tile_id", ""))
            if unit.unit_type == UnitType.NAVY and to_tid == unit.tile_id and not order.get("path"):
                # Navy round-trip chooses intermediate route first; pin choice follows interactively.
                continue
            curr_tile = self.tiles.get(unit.tile_id)
            if curr_tile is None:
                continue
            total = sum(int(v) for v in unit.strength.values() if int(v) > 0)
            if total <= 0:
                continue
            must_leave = _required_pinned_troops(
                unit,
                active_cid,
                curr_tile,
                self.units,
                pact_active=self.pact_active,
                next_tile=self.tiles.get(str(order.get("to_tile_id", ""))),
                countries=self.countries,
            )
            if 0 < must_leave < total:
                info[str(idx)] = {
                    "unit_id": uid,
                    "unit_type": unit.unit_type.value,
                    "tile_id": unit.tile_id,
                    "to_tile_id": str(order.get("to_tile_id", "")),
                    "must_leave": must_leave,
                    "no_command_token": available_command_tokens(
                        active_cid, unit.unit_type, self.units
                    ) <= 0,
                    "strength": {k: int(v) for k, v in unit.strength.items() if int(v) > 0},
                }
        return info

    def _filter_raids_for_viewer(
        self, raids: tuple[dict, ...] | list[dict], viewer_player_id: str | None = None
    ) -> list[dict]:
        if viewer_player_id is None:
            return [dict(r) for r in raids]
        owned = {cid for cid, c in self.countries.items() if c.player_id == viewer_player_id}
        filtered: list[dict] = []
        for raid in raids:
            is_att = bool(owned & set(raid.get("raider_countries", ())))
            is_def = bool(owned & set(raid.get("target_countries", ())))
            if not is_att and not is_def:
                continue
            item = dict(raid)
            item["viewer_role"] = "both" if (is_att and is_def) else ("attacker" if is_att else "defender")
            filtered.append(item)
        return filtered

    def _compute_pending_sea_raids(self, viewer_player_id: str | None = None) -> list[dict]:
        all_raids = compute_pending_sea_raids(
            self.round_state.phase,
            self.countries,
            self.tiles,
            self.units,
            self.raided_sea_tiles,
            pact_active=self.pact_active,
            combat_start_contested_sea_tiles=self.combat_start_contested_sea_tiles,
            raided_sea_targets=self.raided_sea_targets,
        )
        return self._filter_raids_for_viewer(all_raids, viewer_player_id)

    def _compute_available_trades(self) -> dict[str, list[dict]]:
        if self.round_state.phase != Phase.PRODUCTION or self.production_assigning:
            return {}
        from .production import TRADE_BLOCK_SIZES, can_trade_with_neutral

        out: dict[str, list[dict]] = {}
        for cid in self.countries:
            options: list[dict] = []
            for tid, tile in self.tiles.items():
                if can_trade_with_neutral(
                    cid, tile, self.countries, self.tiles, self.units, self.round_traded_countries
                ):
                    recv_res = str(tile.trade_resource)
                    options.append({
                        "tile_id": tid,
                        "trade_resource": recv_res,
                        "receive_amount": TRADE_BLOCK_SIZES[recv_res],
                    })
            out[cid] = options
        return out


def compute_pending_sea_raids(
    phase: Phase,
    countries: dict[str, Country],
    tiles: dict[str, Tile],
    units: dict[tuple[str, str], Unit],
    raided_sea_tiles: tuple[str, ...],
    *,
    pact_active: bool = False,
    combat_start_contested_sea_tiles: tuple[str, ...] = (),
    raided_sea_targets: tuple[str, ...] = (),
) -> list[dict]:
    if phase != Phase.COMBAT:
        return []
    owner_by_tile: dict[str, str] = {}
    for cid, c in countries.items():
        for tid in c.tile_ids:
            owner_by_tile[tid] = cid

    raids: list[dict] = []
    raided_set = set(raided_sea_tiles)
    contested_set = set(combat_start_contested_sea_tiles)
    raided_tgt_set = set(raided_sea_targets)
    for sea_tid, sea_tile in tiles.items():
        if not sea_tile.is_sea or sea_tile.in_conflict or sea_tid in raided_set or sea_tid in contested_set:
            continue
        present_cids: set[str] = set()
        dice_count = 0
        for (uc, _), u in units.items():
            if u.tile_id != sea_tid or u.dived:
                continue
            if u.unit_type not in (UnitType.AIR_FORCE, UnitType.NAVY):
                continue
            cnt = sum(u.strength.values())
            if cnt > 0:
                present_cids.add(uc)
                dice_count += cnt
        if not present_cids or dice_count <= 0:
            continue
        c_list = list(present_cids)
        if any(are_enemies(c_list[i], c_list[j], pact_active=pact_active) for i in range(len(c_list)) for j in range(i + 1, len(c_list))):
            continue

        raider_cid = c_list[0]
        raider_side = "axis" if raider_cid in AXIS_COUNTRIES else "allies"
        raider_alliance = AXIS_COUNTRIES if raider_cid in AXIS_COUNTRIES else ALLIED_COUNTRIES
        raider_countries = sorted(cid for cid in countries if cid in raider_alliance)
        targets: list[dict] = []

        # Enemy convoy fleets in this sea tile (independent of port tiles)
        for conv in sea_tile.convoys:
            if conv.resources.oil + conv.resources.iron + conv.resources.osr <= 0:
                continue
            if f"{sea_tid}:{conv.country_id}" in raided_tgt_set:
                continue
            if are_enemies(raider_cid, conv.country_id, pact_active=pact_active):
                targets.append({
                    "kind": "convoy",
                    "owner": conv.country_id,
                    "label": f"{conv.country_id}护航舰队",
                    "resources": _resources_to_dict(conv.resources),
                })

        if targets:
            raids.append({
                "sea_tile_id": sea_tid,
                "raiding_side": raider_side,
                "raider_countries": raider_countries,
                "target_countries": sorted({str(t["owner"]) for t in targets}),
                "dice_count": dice_count,
                "targets": targets,
            })
    return raids
