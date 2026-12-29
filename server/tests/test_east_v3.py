import json
import random
from collections import Counter
from dataclasses import replace
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from pathlib import Path

from rl.east_v3 import env as v3_env
from rl.east_v3 import front, inference
from server.warroom_server.ai import manager
from server.warroom_server.ai.decision import Decision
from server.warroom_server.game.engine import GameEngine
from server.warroom_server.game.models import UnitType
from server.warroom_server.game.phases import OfficerAssignments, Phase
from server.warroom_server.scenarios import get_data_dir

try:
    import torch  # noqa: F401
    HAS_TORCH = True
except ImportError:
    HAS_TORCH = False


class EastV3EnvAndMaskTests(unittest.TestCase):
    def _planning_engine(self) -> GameEngine:
        eng = GameEngine.from_scenario(
            {"GER": "p1", "SOV": "p2"},
            OfficerAssignments("p1"),
            scenario_path=get_data_dir() / "eastern_front.json",
        )
        eng.settle_economy("p1", expected_round=1)
        return eng

    def test_every_unmasked_unit_destination_pair_is_100pct_legal(self) -> None:
        eng = self._planning_engine()
        for cid in ("GER", "SOV"):
            checked = 0
            for (owner, uid), u in sorted(eng.state.units.items()):
                if owner != cid or sum(u.strength.values()) <= 0:
                    continue
                dests = v3_env.legal_destinations_for_unit(eng.state, cid, uid)
                for dst, _mode, _plen, _mov in dests:
                    dec = Decision(eng.state, cid)
                    # Every single unmasked move must pass atomic Decision.submit without raising.
                    res = dec.submit(GameEngine(eng.state), {"oil_bid": 0, "orders": [{"unit_id": uid, "to_tile_id": dst}]})
                    self.assertEqual(len(res["orders"]), 1)
                    checked += 1
            self.assertGreater(checked, 10, f"{cid} should have rich legal moves on Round 1")

    def test_force_advantage_and_concentrated_three_color_stacks(self):
        even = Counter(inf=3, art=3, arm=2)
        for main in front.GROUND:
            concentrated = Counter(inf=1, art=1, arm=1)
            concentrated[main] = 6
            self.assertGreater(front._front_value(concentrated, even), front._front_value(even, even))
            self.assertGreater(front.production_mix({"G1": concentrated}), front.production_mix({"G1": even}))
        two = Counter(inf=4, arm=4)
        self.assertGreater(front._front_value(Counter(inf=1, art=1, arm=6), two), front._front_value(two, two))
        self.assertEqual(front._front_value(even, two), front._front_value(even + Counter(ftr=4), two))
        stock = {"art": 4, "arm": 6, "inf": 4}
        self.assertEqual(manager._army_reinforcement(stock, {}, 8), {"arm": 6, "art": 1, "inf": 1})
        self.assertEqual(manager._army_reinforcement(stock, {"inf": 6}, 2), {"arm": 1, "art": 1})
        # Reinforcing an existing 1+1+3 armor stack preserves armor as the main arm instead of diluting with inf.
        self.assertEqual(
            manager._army_reinforcement({"inf": 5, "arm": 2}, {"inf": 1, "art": 1, "arm": 3}, 2),
            {"arm": 2},
        )
        # 1+1+N (arm main) > 1+1+N (inf main) > flat 3-color > 2-color > 1-color.
        self.assertGreater(
            front.stack_composition_score({"inf": 1, "art": 1, "arm": 5}),
            front.stack_composition_score({"inf": 5, "art": 1, "arm": 1}),
        )
        self.assertGreater(
            front.stack_composition_score({"inf": 1, "art": 1, "arm": 5}),
            front.stack_composition_score({"inf": 3, "art": 2, "arm": 2}),
        )
        self.assertGreater(
            front.stack_composition_score({"inf": 3, "art": 2, "arm": 2}),
            front.stack_composition_score({"inf": 4, "arm": 3}),
        )
        # Battle tactics bonus strictly prefers force advantage + three colors + 1+1+N.
        rep_11n = {"stage": "结算", "participating_units": {
            "GER": {"inf": 1, "art": 1, "arm": 4},
            "SOV": {"inf": 4, "art": 2},
        }}
        rep_even = {"stage": "结算", "participating_units": {
            "GER": {"inf": 2, "art": 2, "arm": 2},
            "SOV": {"inf": 4, "art": 2},
        }}
        rep_disadv = {"stage": "结算", "participating_units": {
            "GER": {"inf": 6},
            "SOV": {"inf": 1, "art": 1, "arm": 4},
        }}
        self.assertGreater(
            front.battle_tactics_bonus(rep_11n, "GER", "SOV"),
            front.battle_tactics_bonus(rep_even, "GER", "SOV"),
        )
        self.assertGreater(front.battle_tactics_bonus(rep_even, "GER", "SOV"), 0.0)
        self.assertLess(front.battle_tactics_bonus(rep_disadv, "GER", "SOV"), 0.0)

    def test_draft_accounts_for_pins_and_does_not_count_departing_troops(self):
        s = self._planning_engine().state
        plan = front.FrontPlan(s, "GER", "SOV")
        self.assertEqual(plan.own["G8"], {"inf": 2, "art": 2, "arm": 1})
        plan.commit("22", "R4", 3)
        self.assertEqual(+plan.own["G8"], {"inf": 2})
        self.assertEqual(+plan.own["R4"], {"art": 2, "arm": 1})
        self.assertEqual(plan.enemy["R4"], {"inf": 4, "art": 2})
        self.assertEqual(s.units["GER", "22"].tile_id, "G8")

    def test_capture_and_air_raid_opportunities_with_live_weights(self):
        s = self._planning_engine().state
        for army in (False, True):
            units = {k: u for k, u in s.units.items() if u.tile_id != "G6"
                     and (army or k[0] != "SOV" or u.unit_type != UnitType.ARMY)}
            st = replace(s, units=units, pending_deployments={"GER": {"G6": {"arm": 1, "bmr": 1}}})
            dec = Decision(st, "SOV")
            answer = inference.decide(dec, v32=True)
            dec.submit(GameEngine(st), answer)
            attackers = [units["SOV", order["unit_id"]] for order in answer["orders"]
                         if order["to_tile_id"] == "G6"]
            if army:
                self.assertTrue(any(u.unit_type == UnitType.ARMY for u in attackers))
            else:
                self.assertTrue(any(u.strength.get("bmr") for u in attackers))
            plan = front.FrontPlan(st, "SOV", "GER")
            self.assertGreater(plan.score("11", "G6", 3), 0)
            free_target = plan.score("11", "G6", 3)
            plan.enemy["G6"]["ftr"] = 5
            self.assertLess(plan.score("11", "G6", 3), free_target)
            plan.enemy["G6"].clear()
            plan.own["G6"]["bmr"] = 1
            self.assertLess(plan.score("11", "G6", 3), free_target)

    def test_bomb_if_unreachable_by_ground_and_preserve_builds_for_occupation(self):
        s = self._planning_engine().state
        builds = {"arm": 1, "bmr": 1}
        for ground in (False, True):
            units = {k: replace(u, tile_id="G6") for k, u in s.units.items()
                     if k == ("SOV", "11") or (ground and k == ("SOV", "57"))}
            st = replace(s, round_state=replace(s.round_state, phase=Phase.COMBAT),
                         units=units, turn_order=("SOV", "GER"), pending_deployments={"GER": {"G6": builds}},
                         tiles={**s.tiles, "G6": replace(s.tiles["G6"], in_conflict=True)})
            defended = replace(st, units={**units, ("GER", "61"): replace(s.units["GER", "61"], strength={"inf": 1})})
            answer = inference.decide(Decision(defended, "SOV", "G6"), v32=True)
            self.assertEqual(answer["stances"]["bmr"], {"空地支援" if ground else "战略轰炸": 1})
            eng = GameEngine(st)
            eng.combat_open_session("G6")
            with patch("server.warroom_server.game.combat_session.choice", return_value="green"):
                manager.advance(eng, "SOV", adaptive=True)
            report = eng.state.battle_reports[-1]
            if ground:
                self.assertEqual(report["captured_by"], "SOV")
                self.assertEqual(eng.state.pending_deployments["SOV"]["G6"], builds)
                self.assertFalse(report["bomb_casualties"])
            else:
                self.assertIsNone(report["captured_by"])
                self.assertEqual(report["bomb_casualties"], {"GER": {"arm": 1}})
                self.assertEqual(eng.state.pending_deployments["GER"]["G6"], {"bmr": 1})

    def test_build_value_is_denied_by_bombing_and_transferred_on_capture(self):
        state = self._planning_engine().state
        site = {"G6": {"arm": 1}}
        before = v3_env.board_score(replace(state, pending_deployments={"GER": site}), "SOV")
        destroyed = v3_env.board_score(state, "SOV")
        captured = v3_env.board_score(replace(state, pending_deployments={"SOV": site}), "SOV")
        self.assertGreater(destroyed, before)
        self.assertAlmostEqual(captured - before, 2 * (destroyed - before))

    @unittest.skipUnless(HAS_TORCH, "PyTorch not on PYTHONPATH")
    def test_tactical_preferences_match_between_live_play_and_ppo(self):
        from rl.east_v3 import league

        s = self._planning_engine().state
        s = replace(s, pending_deployments={"GER": {"G6": {"arm": 2}}})
        team = inference._team("SOV", True)
        for level in ("strategy", "production"):
            net = league.make_network(level)
            net.load_state_dict({k: torch.from_numpy(v) for k, v in team[level].items()}, strict=False)
            def choose(features):
                result = inference.numpy_predict(team[level], features)
                self.assertEqual(result, league.choose(net, [features], True)[0][0])
                return result
            if level == "strategy":
                plan = v3_env.planning_steps(Decision(s, "SOV"))
                action = None
                while True:
                    try:
                        _, features = plan.send(action)
                    except StopIteration:
                        break
                    action = choose(features)
            else:
                prod = replace(s, round_state=replace(s.round_state, phase=Phase.PRODUCTION))
                features, _ = v3_env.encode_production(prod, "SOV", Decision(prod, "SOV"))
                self.assertTrue(features[2][:, -1].any())
                choose(features)

    def test_soviet_player_openings_submit_in_order_then_release_to_policy(self):
        examples = {
            "sov_r6": "21-R6 11-R6 29-R6 67-R6 66-R6 34-R6 58-R6 26-R6 13-R5",
            "sov_r6_g9": "26-R6 34-R6 58-R6 66-R6 21-R6 11-R6 13-R5 29-G9 67-G9",
        }
        for name, commands in examples.items():
            with self.subTest(opening=name):
                plans, states, soviet_turns = [], [], set()

                def observe(d, plan, result):
                    if d._planning and d._cid == "SOV":
                        plans.append(result)

                sides = set(v3_env.SIDE)
                gen = v3_env.episode_v3(99500000, sides, sides, sides, use_teacher=False,
                                        limit=2, soviet_opening=name, observe=observe, on_finish=states.append)
                answer = None
                while True:
                    try:
                        cid, features = gen.send(answer)
                    except StopIteration:
                        break
                    if cid == "SOV" and features[0] == "strategy":
                        soviet_turns.add(features[-1][1])
                    answer = inference.numpy_predict(inference._team(cid, True)[features[0]], features)
                self.assertEqual(soviet_turns, {2})
                self.assertEqual(len(plans), 2)
                self.assertEqual(plans[0]["oil_bid"], 3)
                self.assertEqual([o["unit_id"] + "-" + o["to_tile_id"] for o in plans[0]["orders"]],
                                 commands.split())
                first = states[0].replay_rounds[0]
                moves = [m for m in first["moves"] if m["country_id"] == "SOV"]
                self.assertEqual(first["bids"]["SOV"], 3)
                self.assertEqual([m["order_index"] for m in moves], list(range(9)))
                self.assertEqual([m["unit_id"] + "-" + m.get("target", m.get("to_tile_id", "")) for m in moves],
                                 commands.split())

    @unittest.skipUnless(HAS_TORCH, "PyTorch not on PYTHONPATH")
    def test_german_training_rotates_soviet_openings_only_in_mix(self):
        from rl.east_v3.league import _opening_schedule
        seeds = range(500, 532)
        expected = {"sov_r6": 4, "sov_r6_g9": 4}
        self.assertEqual(Counter(_opening_schedule("GER", "mix", seeds, 1).values()), expected)
        short = [name for step in range(1, 9)
                 for name in _opening_schedule("GER", "mix", range(1), step).values()]
        self.assertEqual(short, ["sov_r6", "sov_r6_g9"])
        self.assertEqual(_opening_schedule("SOV", "mix", seeds, 1), {})
        self.assertEqual(_opening_schedule("GER", "v31", seeds, 1), {})
        for name in expected:
            self.assertEqual(_opening_schedule("GER", name, seeds, 1), dict.fromkeys(seeds, name))
            with self.assertRaises(ValueError):
                _opening_schedule("SOV", name, seeds, 1)

    @unittest.skipUnless(HAS_TORCH, "PyTorch not on PYTHONPATH")
    def test_oil_schedule_is_balanced_and_disjoint_from_scripted_orders(self):
        from rl.east_v3.league import _bid_schedule, _opening_schedule
        seeds = range(500, 532)
        bids = _bid_schedule("mix", seeds, 1)
        self.assertEqual(Counter(bids.values()), {0: 2, 1: 2, 3: 2, 4: 2})
        for cid in v3_env.SIDE:
            scripts = _opening_schedule(cid, "mix", seeds, 1)
            self.assertTrue(bids.keys().isdisjoint(scripts))
        short = [price for step in range(1, 17)
                 for price in _bid_schedule("mix", range(1), step).values()]
        self.assertCountEqual(short, [0, 1, 3, 4])
        for style, prices in (("high_oil", {3, 4}), ("low_oil", {0, 1})):
            self.assertEqual(set(_bid_schedule(style, seeds).values()), prices)
        for control in ("v31", "current", "dt_balanced", "sov_r6", "sov_r6_g9"):
            self.assertEqual(_bid_schedule(control, seeds, 1), {})

    def test_opponent_oil_changes_only_the_opening_bid(self):
        def play(country, price):
            plans, sampled = {}, set()

            def observe(d, plan, result):
                if d._planning:
                    plans[d._cid, d._state.round_state.round_number] = result

            sides = set(v3_env.SIDE)
            game = v3_env.episode_v3(99710000, sides, sides, sides, use_teacher=False, limit=2,
                                     opponent_opening_bid=(country, price), observe=observe)
            action = None
            while True:
                try:
                    cid, feat = game.send(action)
                except StopIteration:
                    break
                if feat[0] == "strategy" and feat[-1][2]:
                    sampled.add((cid, feat[-1][1]))
                action = inference.numpy_predict(inference._team(cid, True)[feat[0]], feat)
            self.assertNotIn((country, 1), sampled)
            self.assertIn((v3_env.OTHER[country], 1), sampled)
            self.assertIn((country, 2), sampled)
            self.assertEqual(plans[country, 1]["oil_bid"], price)
            return plans

        for country in v3_env.SIDE:
            low, high = play(country, 0), play(country, 4)
            self.assertTrue(low[country, 1]["orders"])
            self.assertEqual(low[country, 1]["orders"], high[country, 1]["orders"])
            # Even a second planner cannot react to an unrevealed enemy bid.
            other = v3_env.OTHER[country]
            self.assertEqual(low[other, 1], high[other, 1])

    def test_autoregressive_random_rollout_never_produces_illegal_action(self) -> None:
        rng = random.Random(1234)

        def random_masked_chooser(_ctrl, features, _det):
            return [(rng.randrange(len(f[2])), 0.0, 0.0) for f in features]

        controllers = {
            ("strategy", "GER"): "rand",
            ("production", "GER"): "rand",
            ("battle", "GER"): "rand",
            ("strategy", "SOV"): "rand",
            ("production", "SOV"): "rand",
            ("battle", "SOV"): "rand",
        }
        paths, stats = v3_env.rollout_v3(
            range(70000000, 70000004),
            controllers,
            ("strategy", "GER"),
            random_masked_chooser,
            limit=10,
            use_teacher=True,
        )
        self.assertEqual(sum(stats.values()), 4)
        self.assertTrue(paths)
        # Verify all 3 autoregressive stages appeared in collected transitions.
        stages_seen = set()
        for path in paths:
            for f, _a, _lp, _v, _r in path:
                st = tuple(int(round(v)) for v in f[2][0, :3])
                stages_seen.add(st)
        self.assertIn((1, 0, 0), stages_seen)  # pick_unit
        self.assertIn((0, 1, 0), stages_seen)  # pick_dest
        self.assertIn((0, 0, 1), stages_seen)  # pick_bid

    def test_v3_production_includes_pure_armor_infantry_and_avoids_siberia_dump(self) -> None:
        eng = self._planning_engine()
        from server.warroom_server.game.phases import Phase

        st = replace(eng.state, round_state=replace(eng.state.round_state, phase=Phase.PRODUCTION))
        for cid in ("GER", "SOV"):
            d = Decision(st, cid)
            feat, plans = v3_env.encode_production(st, cid, d)
            self.assertGreater(len(plans), 4)
            self.assertEqual(feat[2].shape[1], v3_env.PROD_ACT_DIM)
            # At least one candidate must build armor+infantry with zero artillery!
            has_zero_art_arm = any(
                sum(g.get("arm", 0) for g in p["allocations"].values()) >= 2
                and sum(g.get("art", 0) for g in p["allocations"].values()) == 0
                for p in plans
            )
            self.assertTrue(has_zero_art_arm, f"{cid} should have pure arm+inf candidate without forced art")

    def test_soviet_initiative_uses_only_public_bids_and_reserves_production_oil(self):
        state = self._planning_engine().state

        def preferred(cid="SOV", last=-1, oil=6, v32=True, s=state):
            features, bids = v3_env.encode_pick_bid(
                s, cid, v3_env._empty_draft(), oil, 9, last_opp_bid=last, v32=v32)
            self.assertEqual(bids, list(range(oil + 1)))
            return [b for b, row in zip(bids, features[2]) if row[-1]]

        self.assertEqual(preferred(), [])
        self.assertEqual(preferred(last=1), [])
        self.assertEqual(preferred(last=2, oil=5), [3])
        self.assertEqual(preferred(last=2, oil=4), [])
        self.assertEqual(preferred(last=3), [])
        self.assertEqual(preferred(cid="GER", oil=6, last=2), [])
        self.assertEqual(preferred(v32=False, last=2), [])
        reduced = replace(state.countries["GER"].stockpile, oil=1)
        limited = replace(state, countries={**state.countries, "GER": replace(state.countries["GER"], stockpile=reduced)})
        self.assertEqual(preferred(last=2, s=limited), [2])
        public_nn = inference.decide(Decision(state, "SOV"), v32=True, search=False)
        self.assertGreaterEqual(public_nn["oil_bid"], 2)
        self.assertEqual(inference.decide(Decision(state, "SOV"), 2, v32=True, search=False)["oil_bid"], 3)
        public = inference.decide(Decision(state, "SOV"), v32=True, search=True)
        for secret in (0, 4):
            submitted = replace(state, planning_bids={"GER": secret})
            self.assertEqual(inference.decide(Decision(submitted, "SOV"), v32=True, search=False), public_nn)
            self.assertEqual(inference.decide(Decision(submitted, "SOV"), v32=True, search=True), public)

    def test_soviet_approach_cover_follows_draft_without_locking_reserves(self):
        state = self._planning_engine().state
        plan = front.FrontPlan(state, "SOV", "GER")
        previous = front.FrontPlan(state, "SOV", "GER", patch1_policy=True)
        self.assertEqual(plan.approach_needs["R5"], 8)
        self.assertEqual(plan._cover("R5", 6), 1)
        self.assertLess(plan.score("23", "G7", 7), previous.score("23", "G7", 7))
        plan.commit("26", "R5", 6)
        self.assertEqual(plan._cover("R5", 6), 0)
        self.assertEqual(plan._cover("R5", 7, leaving=True), 2)
        self.assertFalse(previous.approach_needs)
        self.assertFalse(front.FrontPlan(state, "GER", "SOV").approach_needs)
        capital_lost = replace(state.countries["SOV"],
                               tile_ids=[t for t in state.countries["SOV"].tile_ids if t != "R1"])
        lost = replace(state, countries={**state.countries, "SOV": capital_lost})
        self.assertFalse(front.FrontPlan(lost, "SOV", "GER").approach_needs)

    def test_threatened_capital_retains_defenders_and_calls_reserves(self):
        from rl.east_v3.inference import decide
        from server.warroom_server.game.models import UnitType

        for cid, near in (("GER", "G4"), ("SOV", "R5")):
            state = self._planning_engine().state
            cap = v3_env.CAP[cid]
            self.assertEqual(v3_env.capital_pressure(state, cid), 0)
            enemy = next(k for k, u in state.units.items()
                         if k[0] != cid and u.unit_type == UnitType.ARMY)
            units = {k: u for k, u in state.units.items() if u.tile_id != near}
            units[enemy] = replace(units[enemy], tile_id=near, strength={"inf": 4})
            for empty in (False, True):
                with self.subTest(country=cid, empty=empty):
                    current = {k: u for k, u in units.items()
                               if not (empty and u.tile_id == cap and u.unit_type == UnitType.ARMY)}
                    st = replace(state, units=current)
                    self.assertEqual(v3_env.capital_pressure(st, cid), 4)
                    decision = Decision(st, cid)
                    answer = decide(decision, v32=True)
                    decision.submit(GameEngine(st), answer)
                    self.assertFalse(any(current[cid, o["unit_id"]].tile_id == cap and
                                         current[cid, o["unit_id"]].unit_type == UnitType.ARMY
                                         for o in answer["orders"]))
                    if empty:
                        self.assertTrue(any(o["to_tile_id"] == cap and
                                            current[cid, o["unit_id"]].unit_type == UnitType.ARMY
                                            for o in answer["orders"]))

    def test_soviet_relief_spends_surplus_steel_and_preserves_scarce_steel(self):
        from server.warroom_server.game.phases import Phase
        from server.warroom_server.ai.resource_policy import flexible_payment

        state = self._planning_engine().state
        country = state.countries["SOV"]
        for iron in (33, 1):
            stock = replace(country.stockpile, oil=9, iron=iron, osr=8)
            st = replace(state, round_state=replace(state.round_state, phase=Phase.PRODUCTION),
                         countries={**state.countries, "SOV": replace(country, stockpile=stock, stress=1)})
            payment = flexible_payment(st, "SOV", 5)
            self.assertEqual(sum(payment.values()), 5)
            self.assertEqual(payment.get("iron", 0), 5 if iron == 33 else 0)
            self.assertEqual(flexible_payment(st, "SOV", iron + 1, ("iron",)), {})
            _, plans = v3_env.encode_production(st, "SOV", Decision(st, "SOV"))
            payments = [p["relief_payment"] for p in plans if p["relief_payment"]]
            self.assertTrue(payments)
            self.assertTrue(all(p == payment for p in payments))

    @unittest.skipUnless(HAS_TORCH, "PyTorch not on PYTHONPATH")
    def test_self_play_starts_from_frozen_v31_and_uses_complete_teams(self):
        from rl.east_v3.league import LeagueV3, LEVELS
        with TemporaryDirectory() as tmp:
            league = LeagueV3(tmp)
            rng = random.Random(33)
            for mode in ("current", "v31", "pool", "best"):
                nets, tree = league._build_opponent("SOV", mode, rng)
                self.assertIsNone(tree)
                self.assertEqual(set(nets), {(level, "SOV") for level in LEVELS})
                for k, model in nets.items():
                    if mode == "current":
                        self.assertIs(model, league.models[k])
                        self.assertIsNot(model, league.reference[k])
                    else:
                        self.assertIs(model, league.reference[k])
                        self.assertFalse(any(p.requires_grad for p in model.parameters()))
            league.save_best_team("SOV")
            nets, _ = league._build_opponent("SOV", "best", rng)
            self.assertTrue(all(not getattr(m, "legacy", False) for m in nets.values()))

    @unittest.skipUnless(HAS_TORCH, "PyTorch not on PYTHONPATH")
    def test_v3_league_warmup_ppo_reload_and_numpy_parity(self) -> None:
        from rl.east_v3 import league as v3_league
        from rl.east_v3 import workflow as v3_workflow
        import numpy as np

        with TemporaryDirectory() as tmp:
            save_dir = Path(tmp) / "v3_save"
            lg = v3_workflow.resume(save_dir, seed=306)
            lg.warmup(games=4, epochs=2, cid="GER")
            lg.warmup(games=4, epochs=2, cid="SOV")
            self.assertIn(("strategy", "GER"), lg.warmed)
            self.assertIn(("strategy", "SOV"), lg.warmed)

            # One PPO step for GER strategy, production, and battle
            for lvl in v3_league.LEVELS:
                lg.train(lvl, cycles=1, games=4, cid="GER", opponent="dt_balanced")
                self.assertEqual(lg.steps[lvl, "GER"], 1)

            # Reload from disk and verify step counts persist
            lg2 = v3_workflow.resume(save_dir, seed=306)
            for lvl in v3_league.LEVELS:
                self.assertEqual(lg2.steps[lvl, "GER"], 1)

            # Verify every scheduled opponent mode resolves cleanly (including dt_easy)
            rng_check = random.Random(7)
            for mode in ("dt_balanced", "dt_blitz", "dt_fortress", "dt_air_raider", "dt_economy_macro", "dt_easy", "pool", "current"):
                opp_nets, dt_factory = lg2._build_opponent("SOV", mode, rng_check)
                if dt_factory is not None:
                    ops = dt_factory(42)
                    self.assertIn("SOV", ops)

            # Verify NumPy inference matches PyTorch argmax across all 3 dedicated strategy heads!
            npz_path = Path(tmp) / "v3_test.npz"
            lg2.export_npz(npz_path, cids=("GER",))
            eng = self._planning_engine()
            legal = {
                uid: dests
                for (ow, uid), u in sorted(eng.state.units.items())
                if ow == "GER" and sum(u.strength.values()) > 0
                and (dests := v3_env.legal_destinations_for_unit(eng.state, "GER", uid))
            }
            draft = v3_env._empty_draft()
            first_uid = sorted(legal)[0]
            feat_u, _ = v3_env.encode_pick_unit(eng.state, "GER", draft, legal, 9)
            feat_d, _ = v3_env.encode_pick_dest(eng.state, "GER", first_uid, draft, legal[first_uid], 9)
            feat_b, _ = v3_env.encode_pick_bid(eng.state, "GER", draft, 4, 9)
            with np.load(npz_path, allow_pickle=False) as f:
                w = {k.split("/", 1)[1]: f[k] for k in f.files if k.startswith("strategy_GER/")}
            self.assertIn("policy_heads.2.0.weight", w)
            for feat in (feat_u, feat_d, feat_b):
                pt_idx = int(v3_league.choose(lg2.models["strategy", "GER"], [feat], True)[0][0])
                np_idx = v3_league.numpy_predict(w, feat)
                self.assertEqual(pt_idx, np_idx)

            # Verify best-checkpoint save & export zip
            lg2.save_best_team("GER")
            zpath = Path(tmp) / "weights.zip"
            v3_workflow.export(lg2, zpath)
            import zipfile
            with zipfile.ZipFile(zpath) as bundle:
                self.assertIn("v32_best.npz", bundle.namelist())
                self.assertIsNone(bundle.testzip())

    def test_parallel_evaluation_matches_serial_reports(self):
        from rl.east_v3.evaluate import compare
        weights = Path(v3_env.__file__).with_name("v32_best.npz")
        with TemporaryDirectory() as tmp:
            serial, parallel = Path(tmp) / "serial", Path(tmp) / "parallel"
            args = dict(baseline="tree", pairs=3, seed=97000002, patch1_policy=True)
            expected = compare(weights, **args, loss_dir=serial)
            self.assertEqual(compare(weights, **args, loss_dir=parallel, workers=2), expected)
            def files(folder):
                return {p.name: p.read_bytes() for p in folder.iterdir()}
            self.assertEqual(files(serial), files(parallel))

    def test_paired_evaluation_swaps_countries_and_restores_rng(self):
        from rl.east_v3.evaluate import compare
        pilot = Path(v3_env.__file__).with_name("v32_pilot.npz")
        before = random.getstate()
        with TemporaryDirectory() as tmp:
            output = Path(tmp) / "eval"
            result = compare(pilot, baseline="pilot", pairs=1, loss_dir=output)
            summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(len(summary["losses"]), sum(r["loss"] for r in result["candidate"].values()))
            for loss in summary["losses"]:
                record = json.loads((output / loss["file"]).read_text(encoding="utf-8"))
                for point in record["key_events"]:
                    event = record["replay"]["events"][point["index"]]
                    self.assertEqual(event["tile_id"], point["tile"])
                    self.assertEqual(event["round"], point["round"])
                self.assertIn(loss["file"], (output / "summary.md").read_text(encoding="utf-8"))
        self.assertEqual(before, random.getstate())
        self.assertEqual(result["candidate"], result["pilot"])
        for country in ("GER", "SOV"):
            totals = result["candidate"][country]
            self.assertEqual(sum(totals[k] for k in ("win", "loss", "draw", "timeout")), 1)
            self.assertGreater(totals["production"], 0)


if __name__ == "__main__":
    unittest.main()
