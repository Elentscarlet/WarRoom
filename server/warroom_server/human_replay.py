"""Private, player-perspective trajectories for learning from solo human wins."""

from datetime import datetime, timezone
import json
from uuid import UUID, uuid4

from . import __version__, match_history
from .ai.io_log import _replace_text
from .game.movement import AXIS_COUNTRIES


# Only gameplay parameters belong in a demonstration. Never store request envelopes,
# player identities, save payloads, AI prompts, billing details or service credentials.
_ACTION_FIELDS = {
    "settle_economy": "expected_round",
    "pick_turn_order_slot": "slot_index",
    "execute_movement_order": "order_index path leave_strength leave_by_tile",
    "skip_movement_order": "order_index",
    "dispatch_carrier_aircraft": "fleet_unit_id to_tile_id",
    "land_air_unit": "unit_id to_tile_id",
    "undo_air_action": "unit_id",
    "split_unit": "source_unit_id split_strength",
    "merge_units": "source_unit_id target_unit_id",
    "deploy_create_unit": "deploy_strength",
    "deploy_add_to_unit": "target_unit_id deploy_strength",
    "submit_production": "units relief_count relief_payment",
    "assign_production_unit": "troop count",
    "unassign_production_unit": "troop count",
    "discard_production_unit": "troop count",
    "destroy_pending_deployment": "troop",
    "spend_medal_reduce_stress": "count",
    "discard_morale_resources": "payment",
    "desert_morale_troop": "unit_id troop count",
    "choose_neutral_defender": "defender",
    "execute_sea_raid": "sea_tile_id assignments",
    "combat_set_stance": "updates",
    "combat_confirm": "confirmed",
    "combat_assign_hit": "color troop stance actor_country_id unit_id",
    "combat_assign_bombing_die": "target_kind target_key color",
    "combat_assign_bombing_black": "target_kind target_key color",
    "combat_repair_unit": "troop stance resource",
    "combat_retreat_sub": "dest_tile_id",
    "combat_finalize": "controller medals",
}
_ORDER_FIELDS = ("unit_id", "from_tile_id", "to_tile_id", "path")
_OBSERVATION_FIELDS = frozenset("""
    version scenario_id round_number phase units countries planning_bids planning_orders
    turn_order pending_turn_order_country active_movement_country movement_order_states
    movement_log conflict_tiles conflict_flipped_tiles combat_sessions air_actions
    refit_pending_air carrier_pending_fleets production_orders production_pool
    pending_deployments production_assigning phase_confirmations pending_resource_discard
    pending_desertions disabled_railway_tiles disabled_port_tiles bombed_tiles
    round_casualties casualty_totals game_winner game_over_reason
""".split())


def _orders(items):
    return [{k: row[k] for k in _ORDER_FIELDS if k in row} for row in items]


def _observation(view, human):
    result = {k: v for k, v in view.items() if k in _OBSERVATION_FIELDS}
    result["countries"] = {cid: {k: v for k, v in row.items() if k != "player_id"}
                           for cid, row in view["countries"].items()}
    result["planning_orders"] = {cid: _orders(rows) for cid, rows in view["planning_orders"].items()}
    # A combat setup observation must not teach a model to depend on unrevealed enemy stances.
    sessions = {}
    for tid, session in view["combat_sessions"].items():
        if session["stage"] == "setup":
            tokens = [tok if tok["country_id"] == human else
                      {k: tok[k] for k in ("country_id", "unit_id", "troop")}
                      for tok in session["tokens"]]
            session = dict(session, tokens=tokens)
        sessions[tid] = session
    result["combat_sessions"] = sessions
    return result


def _action(payload, view, human):
    kind = payload.get("type")
    if kind in (None, "start_solo", "start_solo_from_save", "get_state"):
        return None
    keys = ("country_id", "tile_id", *_ACTION_FIELDS.get(kind, "").split())
    data = {k: payload[k] for k in keys if k in payload}
    if kind == "submit_planning":
        # Record accepted commands, including the engine's first-order-only rule.
        data["orders"] = view["planning_orders"][human]
        data["oil_bid"] = view["planning_bids"][human]
    if "updates" in data:
        data["updates"] = [{k: u[k] for k in ("troop", "from_stance", "to_stance", "count") if k in u}
                           for u in data["updates"]]
    return {"type": kind, **data}


class HumanWinReplay:
    """Buffer top-level snapshot changes in memory. Publish only after a human victory."""

    def __init__(self, human, provider, *, resumed=False):
        self.human = human
        self.provider = provider
        self.resumed = resumed
        self.previous = {}
        self.frames = []
        self.actions = 0
        self.size = 0

    def observe(self, state, view, payload, ai_mode):
        if self.previous.get("version") == state.version:
            return
        current = _observation(view, self.human)
        action = _action(payload, current, self.human)
        delta = {k: v for k, v in current.items() if self.previous.get(k) != v or k not in self.previous}
        # Freeze mutable lists shared with the engine and client. Each key replaces
        # its entire previous value, so clearing orders/units never resurrects them.
        frame = json.dumps({"action": action, "changes": delta, "ai_mode": ai_mode},
                           ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        self.size += len(frame.encode("utf-8"))
        # Repeated undo/redo can otherwise grow the server session without bound.
        if self.size > 16 * 1024 * 1024:
            raise ValueError("Solo replay exceeded 16 MiB")
        self.frames.append(frame)
        self.previous.update(json.loads(frame)["changes"])
        if action is not None:
            self.actions += 1
        if state.game_winner:
            side = "axis" if self.human in AXIS_COUNTRIES else "allies"
            if state.game_winner == side and self.actions:
                self._save(state, ai_mode)

    def _save(self, state, ai_mode):
        try:
            match_id = UUID(str(state.match_id)).hex
        except ValueError:
            match_id = uuid4().hex  # legacy saves may have arbitrary non-UUID identifiers
        folder = match_history.history_path().parent / "human_wins"
        name = match_id
        if self.resumed:
            # Saves can be resumed multiple times and lack the original decision prefix.
            folder /= "resumed"
            name += "-" + uuid4().hex
        folder.mkdir(parents=True, exist_ok=True)
        record = {
            "schema_version": 1, "game_version": __version__, "match_id": match_id,
            "scenario_id": state.scenario_id, "resumed": self.resumed,
            "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "human_country": self.human, "ai_country": "SOV" if self.human == "GER" else "GER",
            "requested_ai": self.provider, "ai_mode": ai_mode,
            "winner": state.game_winner, "reason": state.game_over_reason,
            "rounds": state.round_state.round_number, "action_count": self.actions,
            "battle_reports": state.battle_reports,
        }
        header = json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        _replace_text(folder / (name + ".json"), header[:-1] + ',"frames":[' + ",".join(self.frames) + "]}")


def transitions(replay):
    """Expand a recorded game into (observation, player action, next observation)."""
    if replay.get("schema_version") != 1:
        raise ValueError("Unsupported replay version")
    observation = {}
    for frame in replay["frames"]:
        after = {**observation, **frame["changes"]}
        if frame["action"] is not None:
            yield observation, frame["action"], after
        observation = after
