import unittest
from dataclasses import replace
from unittest.mock import patch

from server.warroom_server.game import combat_session as combat
from server.warroom_server.ai.manager import advance
from server.warroom_server.game.engine import GameEngine
from server.warroom_server.game.phases import Phase
from server.warroom_server.transport import ClientSession


class SoloAITests(unittest.TestCase):
    def setUp(self):
        self.client = ClientSession()
        self.initial = self.send("start_solo", solo_ai=True)["state"]

    def send(self, kind, country_id="GER", **payload):
        return self.client.handle_message(dict(type=kind, country_id=country_id, **payload))

    @property
    def state(self):
        return self.client.engine.state

    def reload(self):
        data = self.send("export_save")["save_data"]
        self.client = ClientSession("restored")
        return self.send("start_solo_from_save", save_data=data)["state"]

    def test_private_orders_and_save(self):
        orders = self.state.planning_orders["SOV"]
        self.assertTrue(orders)
        self.assertNotIn("SOV", self.initial["planning_bids"])
        self.assertFalse(self.initial["planning_orders"].get("SOV"))
        raw = self.send("export_save")["save_data"]["state"]
        self.assertNotIn("SOV", raw["planning_orders"])
        self.assertNotIn("SOV", raw["planning_bids"])
        self.assertTrue(self.reload()["solo_ai"])
        self.assertEqual(self.state.planning_orders["SOV"], orders)
        with self.assertRaises(PermissionError):
            self.send("cancel_planning", "SOV")
        with self.assertRaises(PermissionError):
            self.send("submit_planning", "SOV")

    def test_manual_match_and_legacy_save(self):
        self.send("start_solo")
        self.assertFalse(self.state.planning_bids)
        self.send("submit_planning", "SOV", oil_bid=2)
        self.assertEqual(self.reload()["planning_bids"], {"SOV": 2})
        self.send("cancel_planning", "SOV")

    def test_soviet_view_and_repeated_updates(self):
        self.send("start_solo")
        self.send("submit_planning", oil_bid=2, orders=[{"unit_id": "11", "to_tile_id": "G6"}])
        view = self.state.to_snapshot(viewer_player_id="ai_SOV")
        self.assertNotIn("GER", view["planning_bids"])
        self.assertFalse(view["planning_orders"]["GER"])
        advance(self.client.engine, "SOV")
        waiting = self.state
        self.assertEqual(waiting.turn_order_picker_queue[0], "GER")
        advance(self.client.engine, "SOV")
        self.assertIs(self.state, waiting)

    def test_reject_unsupported_match_and_phase_bypass(self):
        with self.assertRaises(ValueError):
            self.send("start_solo", "USA", solo_ai=True)
        with self.assertRaises(ValueError):
            self.send("start_solo", solo_ai=True, scenario_id="global_war")
        with self.assertRaises(PermissionError):
            self.send("resolve_movement", expected_round=1)
        with self.assertRaises(PermissionError):
            self.send("finish_combat_phase", country_id=None)

    def test_play_ussr_against_germany_ai_and_save_reload(self):
        sov_client = ClientSession("human-sov")
        init = sov_client.handle_message({
            "type": "start_solo", "country_id": "SOV", "solo_ai": True,
        })["state"]
        self.assertEqual(init["selected_country_id"], "SOV")
        self.assertEqual(init["ai_country_id"], "GER")
        self.assertIn("GER", sov_client.engine.state.planning_bids)
        self.assertNotIn("GER", init["planning_bids"])
        self.assertFalse(init["planning_orders"].get("GER"))
        with self.assertRaises(PermissionError):
            sov_client.handle_message({"type": "cancel_planning", "country_id": "GER"})
        saved = sov_client.handle_message({"type": "export_save"})["save_data"]
        self.assertEqual(saved["selected_country_id"], "SOV")
        self.assertEqual(saved["ai_country_id"], "GER")
        self.assertNotIn("GER", saved["state"]["planning_bids"])
        restored = sov_client.handle_message({"type": "start_solo_from_save", "save_data": saved})["state"]
        self.assertEqual(restored["selected_country_id"], "SOV")
        self.assertEqual(restored["ai_country_id"], "GER")
        self.assertIn("GER", sov_client.engine.state.planning_bids)

    def test_ai_waits_for_human_movement(self):
        # Set up a guaranteed human first move independently of the current AI bidding policy.
        orders = self.state.planning_orders["SOV"]
        self.client.engine.cancel_planning("SOV")
        self.client.engine.submit_planning("SOV", 1, orders)
        self.send("submit_planning", oil_bid=2, orders=[{"unit_id": "11", "to_tile_id": "G6"}])
        self.send("pick_turn_order_slot", slot_index=0)
        self.assertEqual(self.state.movement_order_states["GER"], ("pending",))
        self.assertFalse(self.state.movement_log)
        self.send("skip_movement_order", order_index=0)
        self.assertEqual(self.state.round_state.phase.name, "COMBAT")

    def test_penalties_only_resolve_for_ai(self):
        state = replace(self.state, round_state=replace(self.state.round_state, phase=Phase.MORALE),
                        morale_resolving_penalties=True, pending_desertions={"SOV": 1},
                        pending_resource_discard={"SOV": 3, "GER": 1})
        engine = GameEngine(state)
        advance(engine, "SOV")
        self.assertEqual(engine.state.pending_resource_discard, {"GER": 1})
        self.assertFalse(engine.state.pending_desertions)
        self.assertEqual(engine.state.phase_confirmations, ("SOV",))

    def test_soviet_only_battle_does_not_wait_for_germany(self):
        state = self.state
        units = {key: u for key, u in state.units.items() if u.tile_id != "G7"}
        units["SOV", "29"] = replace(units["SOV", "29"], tile_id="G7")
        tiles = {**state.tiles, "G7": replace(state.tiles["G7"], in_conflict=True)}
        engine = GameEngine(replace(state, units=units, tiles=tiles,
                                    round_state=replace(state.round_state, phase=Phase.COMBAT)))
        with patch.object(combat, "roll_d12_batch", return_value={"red": 2}):
            advance(engine, "SOV")
        self.assertIn("G7", engine.state.countries["SOV"].tile_ids)
        self.assertFalse(engine.state.combat_sessions)
        self.assertEqual(engine.state.phase_confirmations, ("SOV",))

    def battle(self, tid):
        self.send("combat_open_session", tile_id=tid)
        self.assertIn("SOV", self.state.combat_sessions[tid]["confirmed_countries"])
        self.send("combat_confirm", tile_id=tid)
        self.resolve_battle(tid)

    def resolve_battle(self, tid):
        for _ in range(80):
            if tid not in self.state.combat_sessions:
                # The last repair confirmation can also finalize the battle.
                self.assertTrue(self.state.tiles[tid].conflict_flipped or not self.state.tiles[tid].in_conflict)
                return
            session = self.state.combat_sessions[tid]
            self.assertFalse(any(session["pending_hits"]["axis"].values()))
            if session["stage"] == "done":
                self.send("combat_finalize", tile_id=tid)
                return
            hits = session["pending_hits"]["allies"]
            color = next((c for c in combat.COLORS if hits.get(c)), None)
            if color:
                token = combat._pick_lowest_hp_token(
                    combat._tokens_by_side(session)["allies"], color, session["stage"])
                self.send("combat_assign_hit", "SOV", actor_country_id="GER", tile_id=tid,
                          color=color, troop=token["troop"], stance=token["stance"])
            else:
                self.send("combat_roll_or_advance", tile_id=tid)
        self.fail("Battle stalled")

    @patch.object(combat, "roll_d12_batch", lambda n: {c: int(c == "black" and n > 0) for c in combat.COLORS})
    def test_round_with_combat_and_production(self):
        self.send("submit_planning")
        self.send("pick_turn_order_slot", slot_index=1)
        conflicts = [tid for tid, t in self.state.tiles.items() if t.in_conflict]
        self.assertTrue(conflicts)
        for tid in conflicts:
            self.battle(tid)
        self.send("finish_combat_phase")
        for air in self.send("get_state")["state"].get("refit_pending_air", []):
            if air["country_id"] == "GER" and air["valid_tiles"]:
                self.send("land_air_unit", unit_id=air["unit_id"], to_tile_id=air["valid_tiles"][0])
        self.send("finish_refit_phase")
        self.send("resolve_morale")
        if self.state.morale_resolving_penalties:
            self.send("finish_morale_penalties")
        self.assertTrue(self.state.production_orders["SOV"]["units"])
        self.assertFalse(self.reload()["production_orders"]["SOV"])
        self.send("submit_production", units={"inf": 1})
        self.assertTrue(self.state.pending_deployments["SOV"])
        self.send("assign_production_unit", tile_id="G1", troop="inf")
        self.send("finish_production_assignment")
        self.assertEqual(self.state.round_state.round_number, 2)
        self.assertEqual(self.state.round_state.phase, Phase.PLANNING)
        self.assertIn("SOV", self.state.planning_bids)
        operations = self.state.previous_operations["SOV"]
        self.assertTrue(operations)
        self.reload()
        self.assertEqual(self.state.previous_operations["SOV"], operations)
        self.send("submit_planning")
        self.send("pick_turn_order_slot", slot_index=self.state.turn_order.index(None))
        for tid, tile in self.state.tiles.items():
            if tile.in_conflict:
                self.battle(tid)
        self.send("finish_combat_phase")
        self.assertEqual(self.state.round_state.phase, Phase.REFIT_DEPLOY)
        self.assertFalse(self.state.pending_deployments.get("SOV"))
        self.assertIn("SOV", self.state.phase_confirmations)

    def test_axis_ai_resolves_bombing_miss_and_hit_dice_without_hanging(self):
        from dataclasses import replace
        from server.warroom_server.game.models import Unit, UnitType
        from server.warroom_server.game.phases import RoundState

        # Human plays SOV, AI plays GER (Axis) with a bomber on R4 (osr=1, no oil/iron).
        sess = ClientSession("human")
        sess.handle_message({
            "type": "start_solo",
            "country_id": "SOV",
            "scenario_id": "eastern_front",
            "solo_ai": True,
        })
        eng = sess.engine
        st = eng.state
        units = {k: u for k, u in st.units.items() if u.tile_id != "R4"}
        units[("GER", "99")] = Unit("99", "R4", UnitType.AIR_FORCE, {"bmr": 1}, False)
        units[("SOV", "98")] = Unit("98", "R4", UnitType.ARMY, {"inf": 2}, False)
        countries = dict(st.countries)
        countries["GER"] = replace(countries["GER"], unit_ids=[u for u in countries["GER"].unit_ids if ("GER", u) in units] + ["99"])
        countries["SOV"] = replace(countries["SOV"], unit_ids=[u for u in countries["SOV"].unit_ids if ("SOV", u) in units] + ["98"])
        tiles = dict(st.tiles)
        tiles["R4"] = replace(tiles["R4"], in_conflict=True, conflict_flipped=False)
        eng._state = replace(
            st,
            round_state=RoundState(round_number=1, phase=Phase.COMBAT, officers=st.round_state.officers),
            countries=countries,
            tiles=tiles,
            units=units,
        )
        # Open session, GER confirms bomber in default 战略轰炸 stance (e.g. chosen by DeepSeek).
        eng.combat_open_session("R4")
        eng.combat_confirm("GER", "R4", True)
        # Patch roll_d12_batch so bombing rolls 1 green (miss), 1 red (miss on R4), 1 yellow (osr), 1 black (infra/osr).
        bomb_roll = {"yellow": 1, "blue": 0, "green": 1, "red": 1, "white": 0, "black": 1}
        with patch.object(combat, "roll_d12_batch", lambda n: dict(bomb_roll) if n == 4 else {c: 0 for c in combat.COLORS}):
            sess.handle_message({"type": "combat_confirm", "country_id": "SOV", "tile_id": "R4", "confirmed": True})
            cur = eng.state.combat_sessions["R4"]
            if cur["stage"] == "air":
                sess.handle_message({"type": "combat_roll_or_advance", "tile_id": "R4", "country_id": "SOV"})
            cur = eng.state.combat_sessions["R4"]
            self.assertEqual(cur["stage"], "bombing")
            # Axis AI must have resolved ALL 4 bombing dice (including miss dice) without hanging on pending_bombing!
            self.assertIsNone(cur.get("pending_bombing"))
            self.assertEqual(cur["remaining_dice"]["axis"], 0)
            self.assertEqual(len(cur.get("bomb_results", [])), 4)
            self.assertIn("未命中", cur.get("bomb_results", []))
