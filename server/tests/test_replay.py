import json
import unittest
from dataclasses import replace

from server.warroom_server.game.engine import GameEngine
from server.warroom_server.game.replay import build_replay
from server.warroom_server.game.save_load import deserialize_match_state, serialize_match_state
from server.warroom_server.match_history import build_match_report, summarize_match_report
from server.warroom_server.transport import ClientSession


class ReplayTest(unittest.TestCase):
    def setUp(self):
        session = ClientSession(player_id="p")
        session.handle_message({"type": "start_solo", "country_id": "GER"})
        self.engine = session.engine
        self.engine.submit_planning("GER", 1, [{"unit_id": "01", "to_tile_id": "A-4"}])

    def start_movement(self):
        self.engine.submit_planning("SOV", 0, [])
        self.engine.pick_turn_order_slot("p", "GER", 0)
        self.engine.pick_turn_order_slot("p", "SOV", 1)

    def test_surrender_respects_reveal_boundaries(self):
        self.assertEqual(build_replay(self.engine.state)["events"], [])
        self.start_movement()
        state = replace(self.engine.state, movement_log=(
            {"country_id": "GER", "order_index": 0, "status": "moved", "unit_id": "secret"},
        ))
        report = build_match_report(GameEngine(state).surrender("axis"), mode="multiplayer")
        self.assertEqual([e["kind"] for e in report["replay"]["events"]], ["initiative"])
        self.assertNotIn("secret", json.dumps(report))
        self.assertNotIn("replay", summarize_match_report(report))

    def test_round_archive_legacy_and_resume(self):
        self.start_movement()
        e = self.engine
        e.skip_movement_order("p", "GER", 0)
        e.finish_combat_phase("p")
        e.finish_refit_phase("p")
        e.resolve_morale("p")
        e.submit_production("p", "GER", {})
        e.submit_production("p", "SOV", {})
        if e.state.production_assigning:
            e.finish_production_assignment("p")
        self.assertEqual(e.state.round_state.round_number, 2)
        self.assertNotIn("replay_rounds", e.state.to_snapshot())
        payload = json.loads(json.dumps(serialize_match_state(e.state)))
        restored, _ = deserialize_match_state(payload)
        self.assertEqual(e.state, restored)
        replay = build_replay(GameEngine(restored).surrender("axis"))
        self.assertFalse(replay["partial"])
        self.assertEqual([e["kind"] for e in replay["events"]], ["initiative", "move", "production"])
        self.assertEqual(replay["events"][1]["target"], "A-4")
        self.assertEqual(replay["events"][1]["status"], "skipped")
        payload["state"]["replay_rounds"][0]["round"] = 2
        with self.assertRaises(ValueError):
            deserialize_match_state(payload)
        del payload["state"]["replay_rounds"]
        legacy, _ = deserialize_match_state(payload)
        self.assertTrue(build_replay(legacy)["partial"])
        self.assertEqual(build_replay(legacy)["events"], [])

    def test_focus_includes_early_battles_and_ranks_capital_first(self):
        battle = {"round": 1, "tile_id": "G6", "stage": "结算",
                  "captured_from": "SOV", "captured_by": "GER"}
        first = {**battle, "casualties": {"SOV": {"inf": 3, "art": 1}},
                 "bomb_casualties": {"SOV": {"inf": 1}}}
        state = replace(self.engine.state, battle_reports=(first, *([battle] * 40), {**battle, "tile_id": "R1"}))
        report = build_match_report(state, mode="solo_offline")
        self.assertEqual(len(report["battle_highlights"]), 40)
        self.assertEqual(len(report["replay"]["events"]), 42)
        self.assertEqual(report["replay"]["focus"], [
            {"country": "SOV", "index": 0, "reason": "loss", "count": 4},
            {"country": "SOV", "index": 41, "reason": "territory"},
        ])
