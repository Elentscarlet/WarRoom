from dataclasses import dataclass, field
from uuid import uuid4

from .economy import _production, expected_country_income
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
    duplicate_order_indices,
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
    # Save-only archive. Sent to players exclusively through the final report.
    replay_rounds: tuple[dict, ...] = ()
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
    # Last two pre-movement land positions. Internal only, never sent in player snapshots.
    army_origins: dict[tuple[str, str], tuple[str, ...]] = field(default_factory=dict)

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
        view.pop("dice_history", None)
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

    def completed_movement_countries(self) -> list[str]:
        # A country reveals all its orders together, even if it acts out of order.
        if self.round_state.phase == Phase.MOVEMENT:
            return [cid for cid in self.turn_order[:self.movement_turn_index] if cid]
        if self.round_state.phase > Phase.MOVEMENT:
            return [cid for cid in self.turn_order if cid]
        return []

    def to_snapshot(self, viewer_player_id: str | None = None) -> dict:
        owned_cids = (
            {cid for cid, c in self.countries.items() if c.player_id == viewer_player_id}
            if viewer_player_id is not None
            else set(self.countries.keys())
        )
        hide_bids = (
            viewer_player_id is not None
            and self.round_state.phase == Phase.PLANNING
            and not self.turn_order_picker_queue
        )
        completed = self.completed_movement_countries()
        visible_orders = owned_cids.union(completed)
        active = (
            self.turn_order[self.movement_turn_index]
            if self.round_state.phase == Phase.MOVEMENT
            and 0 <= self.movement_turn_index < len(self.turn_order)
            else None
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
                if not hide_bids or cid in owned_cids
            },
            "turn_order": list(self.turn_order),
            "pending_turn_order_country": (
                self.turn_order_picker_queue[0] if self.turn_order_picker_queue else None
            ),
            "planning_orders": {
                cid: (list(orders) if cid in visible_orders else [])
                for cid, orders in self.planning_orders.items()
            },
            "movement_order_states": {
                cid: list(states) for cid, states in self.movement_order_states.items()
                if cid in visible_orders
            },
            "completed_movement_countries": completed,
            "active_movement_country": active,
            "movement_pin_info": self._compute_movement_pin_info() if active in owned_cids else {},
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
            "battle_reports": [
                {k: v for k, v in report.items() if k != "dice_history"}
                for report in self.battle_reports
            ],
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
            "movement_log": [entry for entry in self.movement_log if entry.get("country_id") in visible_orders],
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
        duplicates = duplicate_order_indices(orders)
        for idx, order in enumerate(orders):
            if idx in duplicates or (idx < len(states) and states[idx] != "pending"):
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
        if self.scenario_id != "global_war" or self.round_state.phase != Phase.PRODUCTION or self.production_assigning:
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


def _sea_forces(tiles, units):
    forces = {}
    for (cid, uid), unit in sorted(units.items()):
        if unit.dived or unit.unit_type not in (UnitType.AIR_FORCE, UnitType.NAVY):
            continue
        tile = tiles.get(unit.tile_id)
        count = sum(unit.strength.values())
        if tile and tile.is_sea and count > 0:
            forces.setdefault(tile.id, []).append((cid, uid, unit, count))
    return forces


def _opposed(forces, pact_active):
    owners = {cid for cid, *_ in forces}
    return any(are_enemies(a, b, pact_active=pact_active) for a in owners for b in owners)


def contested_seas(tiles, units, pact_active):
    # Only air and naval defenders at combat start block a raid, even if later sunk.
    return tuple(sorted(tid for tid, forces in _sea_forces(tiles, units).items()
                        if _opposed(forces, pact_active)))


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
    blocked = set(raided_sea_tiles) | set(combat_start_contested_sea_tiles)
    done = set(raided_sea_targets)
    by_sea = _sea_forces(tiles, units)
    if not by_sea:
        return []

    coastal = {}
    for cid, country in countries.items():
        for tid in country.tile_ids:
            tile = tiles.get(tid)
            if not tile or tile.is_sea:
                continue
            for port in tile.ports:
                if port.sea_tile not in by_sea or not any(_resources_to_dict(port.production).values()):
                    continue
                # Port damage removes combat support, not the linked convoy (rules p.17).
                limit = _production(tile, countries, strict=False)
                resources = {k: min(v, getattr(limit, k)) for k, v in _resources_to_dict(port.production).items()}
                coastal.setdefault(port.sea_tile, []).append({
                    "id": f"port:{tid}", "kind": "port", "land_tile_id": tid,
                    "owner": cid, "label": f"{tid} 港口", "resources": resources,
                })

    raids = []
    for sea_tid, forces in sorted(by_sea.items()):
        if sea_tid in blocked or _opposed(forces, pact_active):
            continue
        targets = sorted(coastal.get(sea_tid, ()), key=lambda t: t["id"])
        for index, conv in enumerate(tiles[sea_tid].convoys):
            resources = _resources_to_dict(conv.resources)
            if conv.country_id in countries and any(resources.values()):
                targets.append({
                    "id": f"convoy:{conv.country_id}:{index}", "kind": "convoy",
                    "owner": conv.country_id, "label": f"{conv.country_id}护航舰队", "resources": resources,
                })

        # Older saves keyed resolved ocean convoys by owner rather than cluster.
        targets = [t for t in targets if f"{sea_tid}:{t['id']}" not in done
                   and not (t["kind"] == "convoy" and f"{sea_tid}:{t['owner']}" in done)]
        commands = []
        for cid, uid, unit, count in forces:
            options = [t["id"] for t in targets if are_enemies(cid, t["owner"], pact_active=pact_active)]
            if not options:
                continue
            # A carrier air token represents one independent command per fighter.
            for i in range(count if unit.is_carrier_air else 1):
                key = f"{cid}:{uid}" + (f":{i + 1}" if unit.is_carrier_air else "")
                commands.append({
                    "id": key, "country_id": cid, "unit_id": uid, "unit_type": unit.unit_type.value,
                    "carrier_fighter": i + 1 if unit.is_carrier_air else 0,
                    "dice_count": 1 if unit.is_carrier_air else count, "target_ids": options,
                })
        if not commands:
            continue
        eligible = {target for cmd in commands for target in cmd["target_ids"]}
        targets = [t for t in targets if t["id"] in eligible]
        raids.append({
            "sea_tile_id": sea_tid,
            "raiding_side": "axis" if commands[0]["country_id"] in AXIS_COUNTRIES else "allies",
            "raider_countries": sorted({cmd["country_id"] for cmd in commands}),
            "target_countries": sorted({t["owner"] for t in targets}),
            "dice_count": sum(cmd["dice_count"] for cmd in commands),
            "commands": commands,
            "targets": targets,
        })
    return raids
