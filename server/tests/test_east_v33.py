import random
import unittest
from dataclasses import replace
from unittest.mock import patch

import numpy as np

from rl.east_v3 import env as e
from rl.east_v33 import micro, openings, opponents, player, search, tanks, train
from server.warroom_server.game import combat_session as rules
from server.warroom_server.game.movement import navy_round_trip_paths


class EastV33Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.models = search.load(player.BASE)
        cls.state = e.GameEngine(e._start_state()).settle_economy("p1", expected_round=1)

    def tank_state(self, groups):
        units = self.state.units.copy()
        for uid, (tile, troops) in groups.items():
            units["GER", uid] = replace(units["GER", uid], tile_id=tile, strength=troops)
        return replace(self.state, units=units)

    def test_joint_attack_arrives_from_three_origins_without_reorganization(self):
        s = self.tank_state({"22": ("G8", {"arm": 5}), "37": ("G7", {"inf": 1}),
                             "40": ("G9", {"art": 1})})
        bot = tanks.TankPlayer(self.models, 7, k=1)
        game = e.GameEngine(s)
        answer, _ = bot.policy(game, e.Decision(s, "GER"))
        self.assertFalse(answer["reorg"])
        self.assertEqual(answer["oil_bid"], 0)
        self.assertEqual({o["unit_id"] for o in answer["orders"] if o["to_tile_id"] == "R4"
                          and s.units["GER", o["unit_id"]].unit_type == e.UnitType.ARMY}, {"22", "37", "40"})
        game.submit_planning("SOV", 0, [])
        first = game.state.turn_order_picker_queue[0]
        game.pick_turn_order_slot("p1", first, int(first != "GER"))
        game.pick_turn_order_slot("p1", e.OTHER[first], int(first == "GER"))
        bot.act(game, "GER")
        self.assertEqual(tanks._forces(game.state, "GER")["R4"], {"inf": 1, "art": 1, "arm": 5})

    def test_tanks_can_attack_alone_and_use_support_already_on_target(self):
        s = self.tank_state({"22": ("G8", {"arm": 5}), "37": ("R4", {"inf": 1}),
                             "40": ("G9", {"art": 1})})
        own, enemy = tanks._forces(s, "GER"), tanks._forces(s, "SOV")
        moves = tanks._ground_moves(s)
        self.assertEqual(tanks.joint_attack(s, own, enemy, moves, 2), {"22": "R4", "40": "R4"})
        own.pop("R4")
        self.assertEqual(tanks.joint_attack(s, own, enemy, moves, 1), {"22": "R4"})
        self.assertEqual(tanks.joint_attack(s, own, enemy, moves, 0), {})
        self.assertGreater(tanks.tanks_needed({"arm": 5}), tanks.tanks_needed({"inf": 2}))

    def test_joint_attack_respects_shared_pinning(self):
        s = self.tank_state({"22": ("G8", {"arm": 3}), "37": ("G8", {"arm": 3})})
        units = s.units.copy()
        units["SOV", "34"] = replace(units["SOV", "34"], tile_id="G8", strength={"inf": 2})
        s = replace(s, units=units)
        moves = tanks._ground_moves(s)
        self.assertIn("R4", moves["22"])
        self.assertIn("R4", moves["37"])
        moves = {uid: moves[uid] for uid in ("22", "37")}
        self.assertFalse(tanks.joint_attack(s, tanks._forces(s, "GER"), tanks._forces(s, "SOV"), moves, 2))

    def tank_plan(self, state, orders):
        base = dict(oil_bid=3, orders=[dict(unit_id=i, to_tile_id=t) for i, t in orders.items()])
        d = e.Decision(state, "GER")
        bot = tanks.TankPlayer(self.models, 7, k=1)
        with patch.object(tanks, "plan", return_value=(base, [], None)):
            answer, _ = bot.policy(e.GameEngine(state), d)
        moves = {o["unit_id"]: o["to_tile_id"] for o in answer["orders"]}
        self.assertEqual(len(moves), len(answer["orders"]))
        self.assertLessEqual(len(moves), d.payload()["max_orders"])
        self.assertIn(answer["oil_bid"], (0, 1))
        self.assertFalse(answer["reorg"])
        return moves

    def test_opening_keeps_attacks_below_tank_threshold(self):
        raids = {"22": "R4", "40": "R3", "61": "R6", "37": "R5"}
        orders = self.tank_plan(self.state, raids)
        self.assertLessEqual(raids.items(), orders.items())

    def test_main_attack_keeps_surplus_troops_and_other_raids(self):
        s = self.tank_state({"61": ("G6", {"inf": 2, "art": 2, "arm": 4})})
        orders = self.tank_plan(s, {"22": "R4", "40": "R3"})
        self.assertIn(orders["61"], {"R5", "R6"})
        self.assertEqual((orders["22"], orders["40"]), ("R4", "R3"))

    def test_empty_moscow_takes_priority_over_staging_even_with_one_tank(self):
        s = self.tank_state({"48": ("R2", {"arm": 1})})
        s = replace(s, units={k: u for k, u in s.units.items()
                              if k[0] != "SOV" or u.tile_id not in {"R1", "R2"}})
        orders = self.tank_plan(s, {"48": "R4"})
        self.assertEqual(orders["48"], "R1")

    def test_both_capitals_take_priority_over_a_joint_attack(self):
        s = self.tank_state({"22": ("G8", {"arm": 5}), "61": ("R2", {"arm": 6})})
        units = {k: u for k, u in s.units.items() if k[0] != "SOV" or u.tile_id != "R2"}
        units["SOV", "34"] = replace(units["SOV", "34"], tile_id="G4", strength={"arm": 6})
        s = replace(s, units=units)
        self.assertGreater(e.capital_pressure(s, "GER"), 0)
        orders = self.tank_plan(s, {"48": "G8", "61": "R1", "22": "G1"})
        self.assertEqual(list(orders.items())[:2], [("22", "G1"), ("61", "R1")])
        self.assertNotIn("48", orders)

    def test_tank_production_replaces_only_a_missing_gun(self):
        s = replace(self.state, round_state=replace(self.state.round_state, phase=e.Phase.PRODUCTION))
        def purchase(state):
            decision = e.Decision(state, "GER")
            return decision.submit(e.GameEngine(state), tanks.production(decision))["units"]
        self.assertEqual(purchase(s)["arm"], 4)
        s = replace(s, units={k: replace(u, strength={t: n for t, n in u.strength.items() if t != "art"})
                              if k[0] == "GER" else u for k, u in s.units.items()})
        self.assertEqual(purchase(s)["arm"], 3)
        self.assertEqual(purchase(s)["art"], 1)
        self.assertEqual(purchase(replace(s, pending_deployments={"GER": {"G4": {"art": 1}}}))["arm"], 4)

    def test_tanks_are_an_opt_in_german_opponent(self):
        self.assertEqual([train.opponent_for("SOV", i, "tanks") for i in range(8)],
                         ["v32", "tanks", "v32", "ger_r6_0", "v32", "ger_r5_0", "v32", "ger_r4_r6_3"])
        for i in range(8):
            self.assertEqual(train.opponent_for("GER", i, "tanks"), train.opponent_for("GER", i, "g9"))
        with self.assertRaises(ValueError):
            openings.match(("tanks", "ger_r6_0", 8, player.BASE, "v33", "GER"))

    def test_surface_expectation_and_type_advantage(self):
        # Offensive infantry has one HP, is immune to white, and dies on yellow or black.
        tokens = (("inf", "进攻", 1, 1),)
        for immune, faces in ((False, 5), (True, 4)):
            for n in (1, 2, 4, 8):
                loss = micro.expected_loss(tokens, n, immune)
                self.assertAlmostEqual(loss, 3 * (1 - (1 - faces / 12) ** n))
        # Black can set up white on a two-HP tank instead of finishing an infantry.
        stack = (("arm", "进攻", 2, 2), ("inf", "防御", 1, 2))
        self.assertAlmostEqual(micro._land_loss(stack, (0, 0, 0, 0, 1, 1)), 3.2)

    def test_one_artillery_one_infantry_negates_black_and_white(self):
        pair = next(micro._stances({"art": 1, "inf": 1}, False))
        uniform = next(micro._stances({"inf": 2}, False))
        mixed = next(micro._stances({"inf": 1, "arm": 1}, False))
        # Compare incoming fire with the same number of dice, varying enemy diversity.
        mixed = (mixed[0], mixed[1], uniform[2], mixed[3])
        self.assertAlmostEqual(
            micro._estimate(pair, uniform, False, True), micro.expected_loss(pair[3], uniform[2], True)
        )
        self.assertLess(
            micro._estimate(pair, uniform, False, True), micro._estimate(pair, mixed, False, True)
        )

    def test_batched_search_leaves_match_single_map_embeddings(self):
        w = self.models["GER"]["strategy"]
        graphs = [e.graph(self.state, c) for c in e.SIDE]
        singles = np.stack([search.numpy_embeddings(w, g) for g in graphs])
        batch = search.numpy_embeddings(w, np.stack(graphs))
        np.testing.assert_allclose(singles, batch, atol=1e-5)

    def test_minimax_hit_and_escort(self):
        s = {
            "stage": "surface",
            "rolled": True,
            "participants": ["GER", "SOV"],
            "pending_hits": {"axis": {}, "allies": {"black": 1, "white": 1}},
            "tokens": [
                {"country_id": "SOV", "unit_id": "1", "troop": "arm", "stance": "进攻", "hp": 2, "max_hp": 2},
                {"country_id": "SOV", "unit_id": "2", "troop": "inf", "stance": "防御", "hp": 1, "max_hp": 2},
            ],
        }
        self.assertEqual(micro.best_hit(s, "GER")["troop"], "arm")
        self.assertEqual(s["tokens"][0]["hp"], 2)
        s.update(
            tokens=[
                {
                    "country_id": "SOV",
                    "unit_id": "1",
                    "troop": "BB",
                    "stance": "进攻",
                    "hp": 1,
                    "max_hp": 3,
                    "token_id": "B",
                },
                {
                    "country_id": "SOV",
                    "unit_id": "2",
                    "troop": "CR",
                    "stance": "护航",
                    "hp": 2,
                    "max_hp": 2,
                    "token_id": "C",
                },
            ],
            participants=["GER", "SOV"],
            pending_hits={"axis": {}, "allies": {"red": 1}},
        )
        pending = rules.assign_combat_hit(s, "SOV", "red", "BB", "进攻", actor_country_id="GER")
        self.assertEqual(micro.best_hit(pending, "GER"), "escort")

    def test_regret_matching(self):
        x, y = micro.matches([[1, -1], [-1, 1]])
        np.testing.assert_allclose(x, [0.5, 0.5])
        np.testing.assert_allclose(y, [0.5, 0.5])
        x, _ = micro.matches([[2, 2], [0, 1]])
        self.assertGreater(x[0], 0.95)

    def test_search_does_not_read_an_opponents_private_plan_or_consume_live_dice(self):
        secret = replace(
            self.state,
            planning_bids={"SOV": 4},
            planning_orders={"SOV": [{"unit_id": "23", "to_tile_id": "G7"}]},
        )
        before = random.getstate()
        answer, path, mix = search.plan(self.state, "GER", self.models, np.random.default_rng(42), k=2)
        alternate, _, other_mix = search.plan(secret, "GER", self.models, np.random.default_rng(42), k=2)
        self.assertEqual(answer, alternate)
        np.testing.assert_allclose(mix, other_mix)
        self.assertAlmostEqual(mix.sum(), 1)
        self.assertTrue(path)
        self.assertEqual(random.getstate(), before)
        e.Decision(secret, "GER").submit(e.GameEngine(secret), alternate)

    def g9_fighters(self):
        s = self.state
        units = {k: u for k, u in s.units.items() if k[0] == "GER" and u.tile_id not in ("G1", "G9")}
        units["SOV", "13"] = replace(s.units["SOV", "13"], tile_id="G9", strength={"ftr": 4})
        countries = {
            "GER": replace(s.countries["GER"], tile_ids=[t for t in s.countries["GER"].tile_ids if t != "G9"]),
            "SOV": replace(s.countries["SOV"], tile_ids=[*s.countries["SOV"].tile_ids, "G9"]),
        }
        return replace(s, countries=countries, units=units)

    def test_g9_fighters_ignore_empty_g1_even_when_policy_prefers_capital(self):
        s = self.g9_fighters()
        self.assertIn("G1", {d[0] for d in e.legal_destinations_for_unit(s, "SOV", "13")})

        def scores(w, features):
            rows, targets = features[2:4]
            if rows[0, 0]:  # choose the wing over STOP
                return 1 - rows[:, 3]
            return 2 * targets[:, e.INDEX["G1"]] + targets[:, e.INDEX["G8"]]

        with patch.object(search, "numpy_scores", side_effect=scores):
            plans = search.candidates(s, "SOV", None, np.random.default_rng(42), 1, -1)
        self.assertEqual(plans[0][0]["orders"], [{"unit_id": "13", "to_tile_id": "G8"}])

    def test_g1_bomber_order_unlocks_fighter_escort(self):
        s = self.g9_fighters()
        s.units["SOV", "11"] = replace(self.state.units["SOV", "11"], tile_id="G9")
        routes = {uid: [d for d in e.legal_destinations_for_unit(s, "SOV", uid) if d[0] == "G1"]
                  for uid in ("11", "13")}
        steps = e.planning_steps(e.Decision(s, "SOV"), precomputed_legal=routes, avoid_empty_raids=True)
        _, pick = next(steps)
        self.assertEqual(len(pick[2]), 2)  # STOP and the bomber wing
        steps.send(1)
        _, pick = steps.send(0)
        self.assertEqual(len(pick[2]), 2)
        self.assertAlmostEqual(pick[2][1, 24], 4 / 6)
        _, dest = steps.send(1)
        self.assertEqual(dest[3][0].argmax(), e.INDEX["G1"])

    def test_movement_rechecks_g1_after_defenders_leave_or_support_arrives(self):
        s = self.g9_fighters()
        s = replace(s, round_state=replace(s.round_state, phase=e.Phase.MOVEMENT),
                    turn_order=("SOV", "GER"), movement_order_states={"SOV": ("pending",), "GER": ()},
                    planning_orders={"SOV": [{"unit_id": "13", "to_tile_id": "G1"}]})
        self.assertEqual(search.beam(s, "SOV", self.models["SOV"]["strategy"]), [(0, None, None, True)])
        for key, can_fly in [(("SOV", "15"), False), (("SOV", "11"), True),
                             (("SOV", "34"), True), (("GER", "48"), True)]:
            with self.subTest(key=key):
                other = replace(self.state.units[key], tile_id="G1")
                state = replace(s, units={**s.units, key: other})
                self.assertEqual(any(not move[-1] for _, move in search._branches(state, "SOV", 0)), can_fly)

    def test_beam_can_cancel_and_patrol(self):
        s = self.state
        # The Eastern Front scenario only enables two disconnected seas.
        s = replace(
            s,
            tiles={
                **s.tiles,
                "A-5": replace(s.tiles["A-5"], neighbor_ids=["A-4"]),
                "A-4": replace(s.tiles["A-4"], neighbor_ids=["A-5"]),
            },
        )
        s = replace(s, units={k: u for k, u in s.units.items() if u.tile_id != "A-4"})
        start = s.units["GER", "01"].tile_id
        routes = navy_round_trip_paths("GER", start, s.countries, s.tiles, s.scenario_id)
        self.assertTrue(routes)
        state = replace(
            s,
            round_state=replace(s.round_state, phase=e.Phase.MOVEMENT),
            turn_order=("GER", "SOV"),
            movement_order_states={"GER": ("pending", "pending"), "SOV": ()},
            planning_orders={
                "GER": [{"unit_id": "01", "to_tile_id": start}, {"unit_id": "48", "to_tile_id": "R16"}]
            },
        )
        moves = list(search._branches(state, "GER", 0))
        self.assertTrue(any(action[1] in routes for _, action in moves))
        path = search.beam(state, "GER", self.models["GER"]["strategy"])
        self.assertEqual(sorted(row[0] for row in path), [0, 1])
        self.assertTrue(next(row[-1] for row in path if row[0] == 1))
        self.assertEqual(state.movement_order_states["GER"], ("pending", "pending"))

    def test_training_never_collects_battle_gradients(self):
        before = random.getstate()
        _, _, traces, _ = player.play(self.models, 501, "GER", k=2, width=2, train=True)
        self.assertEqual(before, random.getstate())
        self.assertEqual({f[0] for _, trace in traces for f, _ in trace}, {"strategy", "production"})

    def test_player_openings_only_override_soviet_first_planning(self):
        for name, ids in (("r6", "21 11 29 67 66 34 58 26 13"), ("r6_g9", "26 34 58 66 21 11 13 29 67")):
            plan = openings.opening(name)["SOV"]
            self.assertEqual(plan["oil_bid"], 3)
            self.assertEqual([o["unit_id"] for o in plan["orders"]], ids.split())
            expected = ["R6"] * 8 + ["R5"] if name == "r6" else ["R6"] * 6 + ["R5", "G9", "G9"]
            self.assertEqual([o["to_tile_id"] for o in plan["orders"]], expected)
            before = random.getstate()
            row = openings.match(("v32", name, 140000000, None))
            self.assertEqual(random.getstate(), before)
            self.assertEqual(row["first"], "SOV")
            self.assertFalse(row["failed"])
            self.assertGreater(row["round"], 1)

    def test_german_search_does_not_adapt_to_unrevealed_soviet_opening(self):
        rows = [openings.match(("v33", name, 140000000, player.BASE)) for name in opponents.OPENINGS]
        self.assertEqual(rows[0]["bids"]["GER"], rows[1]["bids"]["GER"])
        self.assertEqual(rows[0]["german_targets"], rows[1]["german_targets"])

    def test_german_openings_are_exact_legal_eight_order_plans(self):
        expected = {
            "ger_r6_0": (0, "11-G6 48-G4 22-G4 33-G6 61-R6 14-R6 15-R6 16-R6"),
            "ger_r5_0": (0, "11-G5 48-G4 37-R5 33-G6 61-R5 14-R5 15-R5 16-R5"),
            "ger_r4_r6_3": (3, "22-R4 11-R4 48-G6 61-R6 37-R5 14-R6 15-R6 16-R6"),
        }
        for name, (bid, commands) in expected.items():
            plan = opponents.opening(name)["GER"]
            self.assertEqual(plan["oil_bid"], bid)
            self.assertEqual([o["unit_id"] + "-" + o["to_tile_id"] for o in plan["orders"]], commands.split())
            e.Decision(self.state, "GER").submit(e.GameEngine(self.state), plan)
        self.assertEqual([train.opponent_for("SOV", i, "human") for i in range(6)],
                         ["v32", "ger_r6_0", "v32", "ger_r5_0", "v32", "ger_r4_r6_3"])
        for i in range(6):
            self.assertEqual(train.opponent_for("GER", i, "human"), train.opponent_for("GER", i, "g9"))
        with self.assertRaises(ValueError):
            opponents.SovietPlayer(self.models, 7, "ger_r6_0")

    def test_german_handoff_and_hidden_orders(self):
        seed = 158000000
        rows = [openings.match(("v33", name, seed, player.BASE, "v33", "GER"))
                for name in opponents.GERMAN_OPENINGS]
        self.assertEqual(len({(r["bids"]["SOV"], tuple(r["soviet_targets"])) for r in rows}), 1)
        self.assertEqual([r["bids"]["GER"] for r in rows], [0, 0, 3])
        for row in rows:
            self.assertEqual(len(row["german_targets"]), 8)
        bot = opponents.GermanPlayer(self.models, seed, "ger_r4_r6_3")
        result, turns, _, _ = player.play(self.models, seed, "SOV", german_opponent=bot)
        self.assertEqual(turns, rows[-1]["round"])
        self.assertEqual(result, {"axis": -1, "allies": 1}.get(rows[-1]["outcome"], 0))
        self.assertFalse(bot.traces)

    def test_g9_pool_is_balanced_and_germany_only(self):
        names = [train.opponent_for("GER", i, "g9") for i in range(6)]
        self.assertEqual(names, ["v32", "r6_g9", "v32", "r6_g9_4", "v32", "r6_g9_5"])
        self.assertTrue(all(train.opponent_for("SOV", i, "g9") == "v32" for i in range(6)))
        self.assertTrue(all(train.opponent_for("GER", i, "v32") == "v32" for i in range(6)))
        for name, bid in opponents.G9_BIDS.items():
            plan = opponents.opening(name)["SOV"]
            self.assertEqual(plan["oil_bid"], bid)
            self.assertEqual(plan["orders"], opponents.opening("r6_g9")["SOV"]["orders"])
            e.Decision(self.state, "SOV").submit(e.GameEngine(self.state), plan)

    def test_soviet_handoff_uses_same_match_in_training_and_evaluation(self):
        seed, name = 140000000, "r6_g9_5"
        row = openings.match(("v33", name, seed, player.BASE, "v33"))
        self.assertEqual(row["first"], "SOV")
        self.assertEqual(row["bids"]["SOV"], 5)
        self.assertEqual(row["failed"], [])
        bot = opponents.SovietPlayer(self.models, seed, name)
        result, turns, _, _ = player.play(self.models, seed, "GER", soviet_opponent=bot)
        self.assertEqual(turns, row["round"])
        self.assertEqual(result, {"axis": 1, "allies": -1}.get(row["outcome"], 0))
        self.assertFalse(bot.traces)
