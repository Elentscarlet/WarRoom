import hashlib
import random
import unittest
from unittest.mock import patch
from uuid import UUID

from rl.east_v33 import player, runtime
from server.warroom_server.ai.manager import advance
from server.warroom_server.game.phases import Phase
from server.warroom_server.transport import ClientSession


class SoloV33Tests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(random.setstate, random.getstate())
        random.seed(3307)

    def start(self, human="GER"):
        session = ClientSession("player")
        with patch("server.warroom_server.game.state.uuid4", return_value=UUID(int=3307)):
            reply = session.handle_message(
                {"type": "start_solo", "country_id": human, "solo_ai": True, "ai_provider": "rl"}
            )
        return session, reply["state"]

    def test_selected_model_and_save_restore(self):
        self.assertEqual(
            hashlib.sha256(runtime.WEIGHTS.read_bytes()).hexdigest(),
            "ddaa541a8c89b556de821831645c011e7862c2cb2e08787944727e08ff859798",
        )
        for human, bot in (("GER", "SOV"), ("SOV", "GER")):
            session, snap = self.start(human)
            self.assertEqual((snap["ai_provider"], snap["rl_status"]), ("rl_v33", "applied"))
            self.assertNotIn(bot, snap["planning_bids"])
            self.assertFalse(snap["planning_orders"].get(bot))
            original = session.engine.state
            saved = session.handle_message({"type": "export_save"})["save_data"]
            self.assertEqual(saved["ai_provider"], "rl_v33")
            self.assertNotIn(bot, saved["state"]["planning_orders"])
            restored = ClientSession("another")
            snap = restored.handle_message({"type": "start_solo_from_save", "save_data": saved})["state"]
            self.assertEqual(snap["ai_provider"], "rl_v33")
            self.assertEqual(restored.engine.state.planning_bids, original.planning_bids)
            self.assertEqual(restored.engine.state.planning_orders, original.planning_orders)

    def test_missing_weights_downgrades_and_saves_actual_provider(self):
        with (
            patch.object(runtime, "live_models", side_effect=FileNotFoundError()),
            self.assertLogs("server.warroom_server.transport"),
        ):
            session, snap = self.start()
        self.assertEqual((snap["ai_provider"], snap["rl_status"]), ("rl_v32", "applied"))
        self.assertTrue(session.engine.state.planning_orders["SOV"])
        self.assertEqual(
            session.handle_message({"type": "export_save"})["save_data"]["ai_provider"], "rl_v32"
        )

    @patch("server.warroom_server.match_history.record_finished_match")
    def test_both_sides_finish_using_live_search_and_combat(self, history):
        for human in ("GER", "SOV"):
            with (
                patch.object(player, "plan", wraps=player.plan) as planning,
                patch.object(player, "beam", wraps=player.beam) as movement,
                patch.object(player, "solve_stances", wraps=player.solve_stances) as combat,
                patch.object(player, "best_hit", wraps=player.best_hit) as hits,
                patch.object(player.e, "encode_production", wraps=player.e.encode_production) as production,
            ):
                session, _ = self.start(human)
                engine = session.engine
                for _ in range(5000):
                    state = engine.state
                    if state.game_winner:
                        break
                    if state.round_state.phase == Phase.ECONOMY:
                        engine.settle_economy("player", expected_round=state.round_state.round_number)
                    advance(engine, human)
                    snapshot = session.handle_message({"type": "get_state"})["state"]
                    self.assertEqual(snapshot["ai_provider"], "rl_v33")
                    self.assertEqual(snapshot["rl_status"], "applied")
                    if engine.state is not state:
                        continue
                    self.assertEqual(state.round_state.phase, Phase.COMBAT)
                    if not state.combat_sessions:
                        engine.combat_open_session(
                            next(
                                t for t, x in state.tiles.items() if x.in_conflict and not x.conflict_flipped
                            )
                        )
                    else:
                        tid, battle = next(iter(state.combat_sessions.items()))
                        if battle["stage"] == "done":
                            engine.combat_finalize(tid)
                        else:
                            engine.combat_roll_or_advance(tid)
                            engine.combat_auto_roll(tid)
                self.assertTrue(engine.state.game_winner)
                self.assertEqual(snapshot["final_report"]["ai_mode"], "rl_v33")
                for hook in (planning, movement, combat, hits, production):
                    self.assertTrue(hook.called, hook)
