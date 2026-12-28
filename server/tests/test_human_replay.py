import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from rl.human_replays import examples
from server.warroom_server import human_replay, match_history
from server.warroom_server.ai import llm_client
from server.warroom_server.transport import ClientSession


class HumanReplayTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        config = patch.object(llm_client, "CONFIG_PATH", Path(temp.name) / "deepseek.ini")
        config.start()
        self.addCleanup(config.stop)
        self.folder = match_history.history_path().parent / "human_wins"
        self.session = ClientSession("private-player-id")
        self.send = self.session.handle_message

    def start(self, human="GER", ai=True):
        return self.send({"type": "start_solo", "solo_ai": ai, "country_id": human,
                          "player_name": "private-name", "api_key": "private-key"})["state"]

    def test_winner_only_player_view_and_canonical_actions(self):
        self.start()
        self.send({"type": "get_state"})
        with self.assertRaises(ValueError):
            self.send({"type": "submit_planning", "country_id": "GER", "oil_bid": 500})
        self.send({"type": "submit_planning", "country_id": "GER", "oil_bid": 1,
                   "api_key": "private-key", "orders": [
                       {"unit_id": "61", "to_tile_id": "R6", "note": "private-note"},
                       {"unit_id": "61", "to_tile_id": "R5"},
                   ]})
        self.assertFalse(self.folder.exists())
        self.session.engine.surrender("allies")
        for _ in range(2):
            result = self.send({"type": "get_state"})["state"]
            self.assertNotIn("frames", result["final_report"])
        files = list(self.folder.glob("*.json"))
        self.assertEqual(len(files), 1)
        raw = files[0].read_text(encoding="utf-8")
        self.assertNotIn("private-", raw)
        data = json.loads(raw)
        self.assertEqual(data["match_id"], result["final_report"]["match_id"])
        self.assertEqual(data["action_count"], 1)
        self.assertEqual(len(data["frames"]), 3)
        (before, choice, after), = human_replay.transitions(data)
        self.assertNotIn("SOV", before["planning_bids"])
        self.assertFalse(before["planning_orders"].get("SOV"))
        self.assertEqual(choice["orders"], [{"unit_id": "61", "to_tile_id": "R6"}])
        self.assertEqual(choice["oil_bid"], 1)
        self.assertEqual(after["planning_bids"]["GER"], 1)
        self.assertEqual(data["winner"], "axis")
        sample, = examples(data)
        self.assertEqual(sample["observation"], before)
        self.assertEqual(sample["action"], choice)
        self.assertNotIn("battle_reports", sample)
        self.assertFalse(sample["observation"]["game_winner"])

    def test_draw_and_already_finished_save_are_not_demonstrations(self):
        from dataclasses import replace

        self.start()
        self.send({"type": "submit_planning", "country_id": "GER", "orders": []})
        state = self.session.engine.state
        self.session.engine._state = replace(state, version=state.version + 1, game_winner="draw")
        self.send({"type": "get_state"})
        self.assertFalse(self.folder.exists())
        self.start()
        self.session.engine.surrender("allies")
        save = self.send({"type": "export_save"})["save_data"]
        self.send({"type": "start_solo_from_save", "save_data": save})
        self.assertFalse(self.folder.exists())

    def test_no_loss_sandbox_or_abandoned_game(self):
        self.start()
        self.send({"type": "submit_planning", "country_id": "GER", "orders": []})
        self.start()
        self.send({"type": "vote_surrender", "country_id": "GER", "approve": True})
        self.start(ai=False)
        self.send({"type": "vote_surrender", "country_id": "SOV", "approve": True})
        self.assertFalse(self.folder.exists())

    def test_incremental_reorganization_and_resumed_victory(self):
        self.start("SOV")
        save = self.send({"type": "export_save"})["save_data"]
        self.send({"type": "start_solo_from_save", "save_data": save})
        self.send({"type": "split_unit", "country_id": "SOV",
                   "source_unit_id": "26", "split_strength": {"inf": 1}})
        self.session.engine.surrender("axis")
        self.send({"type": "get_state"})
        self.assertFalse(list(self.folder.glob("*.json")))
        path, = (self.folder / "resumed").glob("*.json")
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertTrue(data["resumed"])
        self.assertEqual(data["human_country"], "SOV")
        (before, action, after), = human_replay.transitions(data)
        self.assertEqual(action["type"], "split_unit")
        self.assertEqual(len(before["units"]) + 1, len(after["units"]))

    def test_write_failure_does_not_prevent_settlement(self):
        self.start()
        self.send({"type": "submit_planning", "country_id": "GER", "orders": []})
        self.session.engine.surrender("allies")
        with patch.object(human_replay, "_replace_text", side_effect=OSError("disk full")):
            with self.assertLogs("server.warroom_server.transport", level="ERROR"):
                result = self.send({"type": "get_state"})
        self.assertEqual(result["state"]["game_winner"], "axis")
        self.assertEqual(len(match_history.list_match_summaries()), 1)
