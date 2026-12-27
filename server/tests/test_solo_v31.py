import random
import unittest
from collections import Counter
from unittest.mock import patch

from rl.east_v3 import inference
from server.warroom_server.ai.manager import advance
from server.warroom_server.game.phases import Phase
from server.warroom_server.transport import ClientSession


class SoloV31Tests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(random.setstate, random.getstate())
        random.seed(3106)

    provider = "rl_v31"

    @classmethod
    def start(cls, country="GER"):
        session = ClientSession("player")
        reply = session.handle_message(dict(type="start_solo", country_id=country,
                                            solo_ai=True, ai_provider=cls.provider))
        return session, reply["state"]

    def test_private_plans_and_save_restore(self):
        for human, bot in (("GER", "SOV"), ("SOV", "GER")):
            session, state = self.start(human)
            self.assertEqual(state["rl_status"], "applied")
            self.assertNotIn("deepseek_status", state)
            self.assertNotIn(bot, state["planning_bids"])
            self.assertFalse(state["planning_orders"].get(bot))
            moves = session.engine.state.planning_orders[bot]
            self.assertTrue(0 < len(moves) <= 9)
            self.assertEqual(len(moves), len({m["unit_id"] for m in moves}))
            saved = session.handle_message({"type": "export_save"})["save_data"]
            self.assertEqual(saved["ai_provider"], self.provider)
            self.assertNotIn("deepseek", saved)
            self.assertNotIn(bot, saved["state"]["planning_orders"])
            restored = ClientSession("restored")
            reply = restored.handle_message(dict(type="start_solo_from_save", save_data=saved))
            self.assertEqual(reply["state"]["rl_status"], "applied")
            self.assertEqual(restored.engine.state.planning_orders[bot], moves)
            reply = restored.handle_message(dict(type="start_solo_from_save", save_data=saved, ai_provider="offline"))
            self.assertEqual(reply["state"]["ai_provider"], "offline")

    def test_missing_model_or_rejected_order_uses_local_tree(self):
        for kwargs in (dict(side_effect=FileNotFoundError()), dict(return_value={"oil_bid": -1, "orders": []})):
            with patch.object(inference, "decide", **kwargs), self.assertLogs("server.warroom_server.transport"):
                session, state = self.start()
            self.assertEqual(state["rl_status"], "fallback")
            self.assertTrue(session.engine.state.planning_orders["SOV"])
            self.assertIsNone(session._ai_task)

    @patch("server.warroom_server.match_history.record_finished_match")
    def test_fallback_survives_reload_and_is_reported(self, history):
        with patch.object(inference, "decide", side_effect=FileNotFoundError()), self.assertLogs(
                "server.warroom_server.transport"):
            session, _ = self.start()
        orders = session.engine.state.planning_orders["SOV"]
        saved = session.handle_message({"type": "export_save"})["save_data"]
        restored = ClientSession("restored")
        with patch.object(inference, "decide") as infer:
            state = restored.handle_message(dict(type="start_solo_from_save", save_data=saved))["state"]
            infer.assert_not_called()
        self.assertEqual(state["rl_status"], "fallback")
        self.assertEqual(state["ai_provider"], self.provider)
        self.assertEqual(restored.engine.state.planning_orders["SOV"], orders)
        result = restored.handle_message(dict(type="vote_surrender", country_id="GER", vote_id="", approve=True))
        report = result["state"]["final_report"]
        self.assertEqual(report["ai_mode"], "offline")
        self.assertIn("降级", report["nations"]["SOV"]["player_name"])
        history.assert_called_once()

    def test_only_previous_revealed_bid_is_used(self):
        session, _ = self.start()
        session._ai_memory["bids"] = [{"r": 1, "GER": 7}]
        saved = session.handle_message({"type": "export_save"})["save_data"]
        with patch.object(inference, "decide", wraps=inference.decide) as infer:
            ClientSession().handle_message(dict(type="start_solo_from_save", save_data=saved))
            self.assertEqual(infer.call_args.args[1], -1)

    @patch("server.warroom_server.match_history.record_finished_match")
    def test_live_opponent_plays_all_three_phases(self, history):
        for human in ("GER", "SOV"):
            phases = Counter()

            def observed(decision, last_bid, **options):
                phases[decision._state.round_state.phase] += 1
                return original(decision, last_bid, **options)

            original = inference.decide
            with patch.object(inference, "decide", side_effect=observed):
                session, _ = self.start(human)
                engine = session.engine
                # Supply the human player's actions via the existing offline bot.
                for _ in range(5000):
                    before = engine.state
                    if before.game_winner or before.round_state.round_number > 40:
                        break
                    if before.round_state.phase == Phase.ECONOMY:
                        engine.settle_economy("player", expected_round=before.round_state.round_number)
                    advance(engine, human)
                    session.handle_message({"type": "get_state"})
                    self.assertNotEqual(session._ai_status, "fallback")
                    if engine.state is not before:
                        continue
                    self.assertEqual(before.round_state.phase, Phase.COMBAT)
                    if not before.combat_sessions:
                        tid = next(k for k, t in before.tiles.items() if t.in_conflict and not t.conflict_flipped)
                        engine.combat_open_session(tid)
                    else:
                        tid, battle = next(iter(before.combat_sessions.items()))
                        if battle["stage"] == "done":
                            engine.combat_finalize(tid)
                        else:
                            engine.combat_roll_or_advance(tid)
                            engine.combat_auto_roll(tid)
                self.assertTrue(engine.state.game_winner)
                self.assertGreater(phases[Phase.PLANNING], 1)
                self.assertGreater(phases[Phase.COMBAT], 0)
                self.assertGreater(phases[Phase.PRODUCTION], 0)


class SoloV32Tests(SoloV31Tests):
    provider = "rl_v32"
