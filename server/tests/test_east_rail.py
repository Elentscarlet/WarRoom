import unittest
from dataclasses import replace

from rl.east_v3 import env, front, inference
from rl.east_v33 import search
from server.warroom_server.game.save_load import deserialize_match_state, serialize_match_state


class RailPlanningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state = env.GameEngine(env._start_state()).settle_economy("p1", expected_round=1)

    def rail(self, state, max_bid=6, last_bid=-1):
        paths = {}
        legal = {uid: env.legal_destinations_for_unit(state, "SOV", uid, rail_paths=paths)
                 for uid in ("34", "58", "66")}
        distance = env._bfs_land_dist(list(state.countries["GER"].tile_ids))
        return front.RailPlan(state, "SOV", "GER", legal, paths, distance, last_bid, max_bid)

    def test_interception_excludes_pinned_forces_and_detects_intermediate_station(self):
        s = self.state
        # German 37 can reach R5, an intermediate node on the R14 -> R4 route.
        units = {k: u for k, u in s.units.items() if k[0] != "GER" or k[1] == "37"}
        exposed = self.rail(replace(s, units=units))
        self.assertIn("R5", exposed.risks["34", "R4"])
        self.assertNotIn(("66", "R4"), exposed.risks)  # adjacent step
        units["SOV", "23"] = replace(units["SOV", "23"], tile_id="G7", strength={"inf": 8})
        pinned = self.rail(replace(s, units=units))
        self.assertFalse(pinned.risks["34", "R4"])

    def test_bid_protects_shared_reinforcements_without_counting_a_train_twice(self):
        rail = self.rail(self.state)
        self.assertEqual(rail.bid_score(3), 0)
        rail.commit("66", "R4", 3)
        self.assertEqual(rail.exposed, 0)
        before = rail.adjustment("58", "R4")
        rail.commit("34", "R4", 4)
        self.assertLess(rail.adjustment("58", "R4"), before)
        small = rail.bid_score(3)
        rail.commit("58", "R4", 3)
        self.assertEqual(rail.exposed, 7)
        self.assertGreater(rail.bid_score(3), small)
        self.assertGreater(rail.bid_score(3), rail.bid_score(2))
        self.assertGreater(rail.bid_score(2), rail.bid_score(1))
        self.assertLess(rail.bid_score(4), rail.bid_score(3))

    def test_rear_stagnation_uses_two_rounds_and_resets_after_advancing(self):
        s = self.state
        def stalled(*tiles):
            return self.rail(replace(s, army_origins={("SOV", "34"): tiles}))

        self.assertNotIn("34", stalled("R14").stalled)
        self.assertNotIn("34", stalled("R16", "R16").stalled)
        slow = stalled("R14", "R14")
        self.assertIn("34", slow.stalled)
        self.assertGreater(slow.adjustment("34", "R1"), slow.adjustment("34", "R4"))
        self.assertLess(slow.adjustment("34", "R16"), self.rail(s).adjustment("34", "R16"))
        self.assertGreater(self.rail(s, max_bid=1).adjustment("34", "R1"),
                           self.rail(s, max_bid=1).adjustment("34", "R4"))

    def test_history_survives_reload_without_revealing_it_in_snapshots(self):
        s = replace(self.state, army_origins={("SOV", "34"): ("R16", "R14")})
        game = env.GameEngine(s)
        game.submit_planning("GER", 1, [])
        game.submit_planning("SOV", 0, [])
        game.pick_turn_order_slot("p1", "GER", 0)
        self.assertEqual(game.state.army_origins, s.army_origins)
        game.pick_turn_order_slot("p1", "SOV", 1)
        self.assertEqual(game.state.army_origins["SOV", "34"], ("R14", "R14"))
        self.assertNotIn("army_origins", game.state.to_snapshot(viewer_player_id="p1"))
        data = serialize_match_state(game.state)
        restored, _ = deserialize_match_state(data)
        self.assertEqual(restored.army_origins, game.state.army_origins)
        data["state"].pop("army_origins")
        legacy, _ = deserialize_match_state(data)
        self.assertEqual(legacy.army_origins, {})
        data["state"]["army_origins"] = [["SOV", "34", "bad"]]
        with self.assertRaises(ValueError):
            deserialize_match_state(data)

    def test_v32_protects_opening_and_never_uses_unrevealed_bid(self):
        s = self.state
        secret = replace(s, planning_bids={"GER": 4}, planning_orders={"GER": []})
        plan = inference.decide(env.Decision(s, "SOV"), v32=True)
        self.assertEqual(plan, inference.decide(env.Decision(secret, "SOV"), v32=True))
        self.assertGreater(plan["oil_bid"], 2)
        self.assertEqual({o["unit_id"] for o in plan["orders"] if o["to_tile_id"] == "R4"}
                         & {"34", "58"}, {"34", "58"})
        sov = s.countries["SOV"]
        limited = replace(s, countries={**s.countries, "SOV": replace(sov, stockpile=replace(sov.stockpile, oil=1))})
        plan = inference.decide(env.Decision(limited, "SOV"), v32=True)
        env.Decision(limited, "SOV").submit(env.GameEngine(limited), plan)
        self.assertLessEqual(plan["oil_bid"], 1)
        destinations = {o["unit_id"]: o["to_tile_id"] for o in plan["orders"]}
        for uid in ("34", "58"):
            self.assertIn((uid, destinations[uid]), self.rail(limited, max_bid=1).staging)

    def test_v32_opening_reinforcements_arrive_after_movement(self):
        game = env.GameEngine(self.state)
        for cid in ("GER", "SOV"):
            decision = env.Decision(game.state, cid)
            decision.submit(game, inference.decide(decision, v32=True))
        game.pick_turn_order_slot("p1", "SOV", 0)
        game.pick_turn_order_slot("p1", "GER", 1)
        after = game.resolve_movement("p1", expected_round=1)
        for uid in ("34", "58"):
            self.assertEqual(after.units["SOV", uid].tile_id, "R4")
        self.assertEqual(after.units["GER", "48"].tile_id, "G8")

    def test_search_values_real_rail_interruptions_in_both_orders(self):
        s = self.state
        orders = {"SOV": [{"unit_id": "34", "to_tile_id": "R4"}],
                  "GER": [{"unit_id": "22", "to_tile_id": "R4"}]}
        def simulate(first):
            state = replace(s, round_state=replace(s.round_state, phase=env.Phase.MOVEMENT),
                            turn_order=(first, env.OTHER[first]), planning_orders=orders)
            return env.GameEngine(state).resolve_movement("p1", expected_round=1)

        blocked = simulate("GER")
        self.assertLess(search.rail_balance(s, blocked, "SOV"), 0)
        self.assertGreater(search.rail_balance(s, blocked, "GER"), 0)
        self.assertEqual(search.rail_balance(s, simulate("SOV"), "SOV"), 0)

    def test_production_prefers_frontline_composition(self):
        troops = {"inf": 1, "art": 1, "arm": 4}
        self.assertGreater(front.production_mix({"G6": troops}, self.state, "GER"),
                           front.production_mix({"G1": troops}, self.state, "GER"))
