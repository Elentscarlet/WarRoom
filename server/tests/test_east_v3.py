import random
from dataclasses import replace
from tempfile import TemporaryDirectory
import unittest
from pathlib import Path

from rl.east_v3 import env as v3_env
from server.warroom_server.ai.decision import Decision
from server.warroom_server.game.engine import GameEngine
from server.warroom_server.game.phases import OfficerAssignments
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

    def test_paired_evaluation_swaps_countries_and_restores_rng(self):
        from rl.east_v3.evaluate import compare
        pilot = Path(v3_env.__file__).with_name("v32_pilot.npz")
        before = random.getstate()
        result = compare(pilot, baseline="pilot", pairs=1)
        self.assertEqual(before, random.getstate())
        self.assertEqual(result["candidate"], result["pilot"])
        for country in ("GER", "SOV"):
            totals = result["candidate"][country]
            self.assertEqual(sum(totals[k] for k in ("win", "loss", "draw", "timeout")), 1)
            self.assertGreater(totals["production"], 0)


if __name__ == "__main__":
    unittest.main()
