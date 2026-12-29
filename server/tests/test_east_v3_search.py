"""Tests for combat micro-solver, variance reduction, planning equilibrium search, and movement search."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
import random
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from rl.east_v3 import combat_solver, env as v3_env, inference, movement_search, search
from server.warroom_server.ai import manager
from server.warroom_server.ai.decision import Decision
from server.warroom_server.game.combat_session import (
    DICE_FACES,
    confirm_combat_session,
    open_combat_session,
    roll_or_advance_combat,
    set_combat_stances,
)
from server.warroom_server.game.engine import GameEngine
from server.warroom_server.game.models import Resources, Unit, UnitType
from server.warroom_server.game.phases import OfficerAssignments, Phase
from server.warroom_server.scenarios import get_data_dir

try:
    import torch  # noqa: F401
    HAS_TORCH = True
except ImportError:
    HAS_TORCH = False


def _planning_engine() -> GameEngine:
    eng = GameEngine.from_scenario(
        {"GER": "p1", "SOV": "p2"},
        OfficerAssignments("p1"),
        scenario_path=get_data_dir() / "eastern_front.json",
    )
    eng.settle_economy("p1", expected_round=1)
    return eng


def _mc_land_battle(ax_stances, al_stances, trials: int = 800, seed: int = 42, *, is_sea: bool = False):
    """Run Monte Carlo simulations of real `combat_session` rules with greedy auto-hit."""
    rng = random.Random(seed)
    saved = random.getstate()
    import server.warroom_server.game.combat_session as cs
    orig_choice = cs.choice
    cs.choice = rng.choice
    try:
        ax_cas = Counter()
        al_cas = Counter()
        base_eng = _planning_engine()
        base_s = base_eng.state
        tid = "A-5" if is_sea else "R4"
        units = {}
        ax_id, al_id = 1, 1
        for tr, m in ax_stances.items():
            cnt = sum(m.values())
            if cnt > 0:
                ut = UnitType.AIR_FORCE if tr in ("ftr", "bmr") else (UnitType.NAVY if is_sea else UnitType.ARMY)
                units[("GER", f"{ax_id}")] = Unit(f"{ax_id}", tid, ut, {tr: cnt}, False)
                ax_id += 1
        for tr, m in al_stances.items():
            cnt = sum(m.values())
            if cnt > 0:
                ut = UnitType.AIR_FORCE if tr in ("ftr", "bmr") else (UnitType.NAVY if is_sea else UnitType.ARMY)
                units[("SOV", f"{al_id}")] = Unit(f"{al_id}", tid, ut, {tr: cnt}, False)
                al_id += 1

        # Countries with generous resources so repair matches repair_budget=100
        countries = {
            c: replace(co, stockpile=Resources(oil=50, iron=50, osr=50))
            for c, co in base_s.countries.items()
        }
        tiles = {**base_s.tiles, tid: replace(base_s.tiles[tid], in_conflict=True)}

        for _ in range(trials):
            sess = open_combat_session(tid, tiles[tid], units, ("GER", "SOV"))
            ax_upds = [{"troop": tr, "to_stance": st, "count": n} for tr, m in ax_stances.items() for st, n in m.items()]
            al_upds = [{"troop": tr, "to_stance": st, "count": n} for tr, m in al_stances.items() for st, n in m.items()]
            if ax_upds:
                sess = set_combat_stances(sess, "GER", ax_upds)
            if al_upds:
                sess = set_combat_stances(sess, "SOV", al_upds)
            if "GER" in sess["participants"]:
                sess = confirm_combat_session(sess, "GER", True, countries, tiles)
            if "SOV" in sess["participants"]:
                sess = confirm_combat_session(sess, "SOV", True, countries, tiles)

            c_cur, t_cur = dict(countries), dict(tiles)
            for _step in range(80):
                if sess["stage"] == "done":
                    break
                if sess.get("pending_escort_target"):
                    esc = sess["pending_escort_target"]
                    e_cid = "GER" if esc["side"] == "axis" else "SOV"
                    if combat_solver.solve_escort_decision(sess, e_cid, esc):
                        sess = cs.assign_combat_hit(sess, e_cid, esc["color"], "CR", "护航", actor_country_id=e_cid)
                    else:
                        sess = cs.decline_combat_escort(sess, e_cid)
                    continue
                assigned = False
                for side_name, actor_cid in (("axis", "SOV"), ("allies", "GER")):
                    ph = sess["pending_hits"].get(side_name, {})
                    if ph:
                        col = next((c for c in cs.COLORS if ph.get(c, 0) > 0), None)
                        if col:
                            tok = manager._pick_hit_target(cs._tokens_by_side(sess)[side_name], col, sess["stage"], ph)
                            if tok:
                                sess = cs.assign_combat_hit(
                                    sess, tok["country_id"], col, tok["troop"], tok["stance"],
                                    actor_country_id=actor_cid, unit_id=tok["unit_id"]
                                )
                                assigned = True
                                break
                if not assigned:
                    sess, c_cur, t_cur = roll_or_advance_combat(sess, c_cur, t_cur)
            # Tally losses (units at hp==0 OR hp==1 & max_hp>=2 non-SS that aren't repaired; here repair_budget=100 so hp==1 survives unless dead)
            for tok in sess["tokens"]:
                if int(tok["hp"]) <= 0:
                    (ax_cas if tok["country_id"] == "GER" else al_cas)[tok["troop"]] += 1
        return (
            {k: v / trials for k, v in ax_cas.items()},
            {k: v / trials for k, v in al_cas.items()},
        )
    finally:
        cs.choice = orig_choice
        random.setstate(saved)


class CombatMicroSolverTests(unittest.TestCase):
    def test_expected_outcome_matches_monte_carlo(self):
        scenarios = [
            (
                "3-color land battle",
                {"inf": {"防御": 2}, "art": {"对地": 2}, "arm": {"进攻": 2}},
                {"inf": {"防御": 4}, "art": {"对地": 2}},
                False,
            ),
            (
                "air + ground battle",
                {"ftr": {"制空": 2}, "inf": {"进攻": 2}, "arm": {"进攻": 2}},
                {"ftr": {"制空": 1}, "bmr": {"空地支援": 1}, "inf": {"防御": 3}},
                False,
            ),
            (
                "empty tile garrison roll",
                {"inf": {"进攻": 2}, "arm": {"进攻": 1}},
                {},
                False,
            ),
            (
                "naval with CR escort and SS",
                {"BB": {"进攻": 1}, "CR": {"护航": 1}, "SS": {"潜航": 2}},
                {"BB": {"进攻": 1}, "CR": {"进攻": 1}, "CV": {"防空": 1}},
                True,
            ),
        ]
        base_s = _planning_engine().state
        from server.warroom_server.game.combat_session import _has_port_support
        for label, ax_st, al_st, is_sea in scenarios:
            with self.subTest(scenario=label):
                tid = "A-5" if is_sea else "R4"
                port_sup = (
                    {
                        "axis": _has_port_support(tid, "axis", base_s.countries, base_s.tiles),
                        "allies": _has_port_support(tid, "allies", base_s.countries, base_s.tiles),
                    }
                    if is_sea
                    else None
                )
                exp_res = combat_solver.expected_combat_outcome(
                    ax_st, al_st,
                    is_sea=is_sea,
                    tile_owner_side="allies",
                    port_support=port_sup,
                    repair_budget={"axis": 100.0, "allies": 100.0},
                )
                mc_ax, mc_al = _mc_land_battle(ax_st, al_st, trials=600, seed=101, is_sea=is_sea)
                for side_name, exp_c, mc_c in (("axis", exp_res.axis_casualties, mc_ax), ("allies", exp_res.allies_casualties, mc_al)):
                    diff = abs(sum(exp_c.values()) - sum(mc_c.values()))
                    self.assertLess(
                        diff,
                        0.35,
                        f"{label} {side_name}: expected={sum(exp_c.values()):.3f} ({exp_c}) vs MC={sum(mc_c.values()):.3f} ({mc_c})",
                    )

    def test_zero_sum_solver_finds_saddle_and_mixed_equilibrium(self):
        # Matching Pennies (no pure saddle)
        m = np.array([[1.0, -1.0], [-1.0, 1.0]])
        pr, pc, val = combat_solver.solve_zero_sum_game(m, iters=300)
        self.assertAlmostEqual(val, 0.0, delta=0.08)
        self.assertAlmostEqual(pr[0], 0.5, delta=0.08)
        self.assertAlmostEqual(pc[0], 0.5, delta=0.08)

        # Pure saddle point
        m2 = np.array([[3.0, 2.0, 4.0], [1.0, 0.0, 2.0]])
        pr2, pc2, val2 = combat_solver.solve_zero_sum_game(m2)
        self.assertAlmostEqual(val2, 2.0, delta=1e-9)
        self.assertEqual(int(pr2.argmax()), 0)
        self.assertEqual(int(pc2.argmax()), 1)

    def test_hit_allocation_dp_finds_black_white_synergy_and_type_strip(self):
        # Enemy has 1 arm (hp=2), 1 inf (hp=1, 防御 -> white eligible), pending: 1 black + 1 white
        # Optimal play: black hits arm (hp 2 -> 1), then white kills arm (or inf); greedy might kill inf with black and leave white hitting nothing valuable!
        sess = {
            "is_sea": False,
            "stage": "surface",
            "tokens": [
                {"token_id": "t1", "country_id": "SOV", "unit_id": "u1", "troop": "arm", "stance": "进攻", "hp": 2, "max_hp": 2, "escaped": False},
                {"token_id": "t2", "country_id": "SOV", "unit_id": "u1", "troop": "inf", "stance": "防御", "hp": 2, "max_hp": 2, "escaped": False},
            ],
        }
        tok = combat_solver.solve_hit_allocation(sess, "allies", "surface", {"black": 1, "white": 1})
        self.assertIsNotNone(tok)
        self.assertEqual(tok["troop"], "arm")

    def test_bomber_preserves_spoils_when_ground_captures_empty_factory(self):
        s = _planning_engine().state
        units = {
            ("SOV", "11"): replace(s.units["SOV", "11"], tile_id="G6"),
            ("SOV", "57"): replace(s.units["SOV", "57"], tile_id="G6"),
        }
        st = replace(
            s,
            round_state=replace(s.round_state, phase=Phase.COMBAT),
            units=units,
            pending_deployments={"GER": {"G6": {"arm": 1, "bmr": 1}}},
            tiles={**s.tiles, "G6": replace(s.tiles["G6"], in_conflict=True)},
        )
        sol = combat_solver.solve_battle_stances(st, "SOV", "G6")
        self.assertEqual(sol["stances"]["bmr"], {"空地支援": 1})

    def test_pin_leave_solver_preserves_three_color_attack_force(self):
        leave = combat_solver.choose_pin_leave(
            {"inf": 2, "art": 1, "arm": 2},
            must_leave=1,
            dst_own={},
            dst_enemy={"inf": 3, "art": 1},
        )
        # Leaving 1 infantry keeps 1+1+2 three-color stack advancing
        self.assertEqual(leave, {"inf": 1})


class SearchAndPrivacyTests(unittest.TestCase):
    def test_equilibrium_search_has_zero_hidden_info_leakage_and_is_deterministic(self):
        eng = _planning_engine()
        s = eng.state
        # Inject wildly different hidden Soviet plans/bids into state
        s1 = replace(
            s,
            planning_orders={"SOV": [{"unit_id": "11", "to_tile_id": "G6"}]},
            planning_bids={"SOV": 6},
        )
        s2 = replace(
            s,
            planning_orders={"SOV": [{"unit_id": "21", "to_tile_id": "R6"}, {"unit_id": "29", "to_tile_id": "G9"}]},
            planning_bids={"SOV": 0},
        )
        rng_before = random.getstate()
        ans1 = search.equilibrium_plan(s1, "GER", last_opp_bid=-1)
        rng_mid = random.getstate()
        ans2 = search.equilibrium_plan(s2, "GER", last_opp_bid=-1)
        self.assertEqual(ans1, ans2)
        self.assertEqual(rng_before, rng_mid)
        # Validate legality through Decision.submit
        Decision(s, "GER").submit(GameEngine(s), ans1)

    def test_turn_order_picker_ignores_hidden_opponent_orders(self):
        s = _planning_engine().state
        own_orders = [{"unit_id": "22", "to_tile_id": "R4"}]
        s1 = replace(
            s,
            planning_orders={"GER": own_orders, "SOV": [{"unit_id": "11", "to_tile_id": "G1"}]},
            planning_bids={"GER": 3, "SOV": 2},
            turn_order_picker_queue=("GER", "SOV"),
            turn_order=(None, None),
        )
        s2 = replace(
            s,
            planning_orders={"GER": own_orders, "SOV": []},
            planning_bids={"GER": 3, "SOV": 2},
            turn_order_picker_queue=("GER", "SOV"),
            turn_order=(None, None),
        )
        self.assertEqual(
            search.choose_turn_order_slot(s1, "GER"),
            search.choose_turn_order_slot(s2, "GER"),
        )

    def test_movement_beam_and_mcts_skip_trapped_attack_and_respect_privacy(self):
        eng = _planning_engine()
        s = eng.state
        # Scenario: GER moves 2nd; SOV piled 8 armies onto R4, while GER only has 1 tiny inf attacking R4.
        # Skipping the suicidal attack preserves the unit!
        tiny_ger = Unit("1", "G8", UnitType.ARMY, {"inf": 1}, used=False)
        huge_sov = Unit("2", "R4", UnitType.ARMY, {"inf": 4, "art": 2, "arm": 3}, used=False)
        units = {("GER", "1"): tiny_ger, ("SOV", "2"): huge_sov}
        st_2nd = replace(
            s,
            round_state=replace(s.round_state, phase=Phase.MOVEMENT),
            units=units,
            turn_order=("SOV", "GER"),
            movement_turn_index=1,
            planning_orders={"GER": [{"unit_id": "1", "to_tile_id": "R4"}], "SOV": []},
            movement_order_states={"GER": ("pending",), "SOV": ()},
        )
        beam_seq = movement_search.plan_movement_beam(st_2nd, "GER", beam_width=4)
        self.assertTrue(beam_seq)
        self.assertEqual(beam_seq[0]["action"], "skip")

        mcts_seq = movement_search.plan_movement_mcts(st_2nd, "GER", simulations=24)
        self.assertTrue(mcts_seq)
        self.assertEqual(mcts_seq[0]["action"], "skip")

        # Privacy check when moving 1st: mutating foe's hidden planning_orders produces identical result
        st_1st_a = replace(st_2nd, turn_order=("GER", "SOV"), movement_turn_index=0, planning_orders={"GER": st_2nd.planning_orders["GER"], "SOV": [{"unit_id": "2", "to_tile_id": "G8"}]})
        st_1st_b = replace(st_2nd, turn_order=("GER", "SOV"), movement_turn_index=0, planning_orders={"GER": st_2nd.planning_orders["GER"], "SOV": []})
        self.assertEqual(
            movement_search.plan_movement_beam(st_1st_a, "GER"),
            movement_search.plan_movement_beam(st_1st_b, "GER"),
        )


class VarianceReductionTests(unittest.TestCase):
    def test_crn_dice_stream_reproducible_without_mutating_global_rng(self):
        rng_state = random.getstate()
        s1 = v3_env.CRNDiceStream(12345)
        s2 = v3_env.CRNDiceStream(12345)
        key = (1, "R4", "surface", 1, 10)
        self.assertEqual(s1.roll_batch(10, key), s2.roll_batch(10, key))
        self.assertEqual(s1.roll_batch(10, key), s2.roll_batch(10, key))
        self.assertEqual(rng_state, random.getstate())

    def test_expected_combat_mode_is_deterministic_across_runs(self):
        def run_once():
            learners = set(v3_env.SIDE)
            gen = v3_env.episode_v3(
                99000100, learners, learners, learners,
                use_teacher=False, limit=6,
                combat_mode="expected",
                use_micro_solver=True,
                rao_blackwell_battle_reward=True,
            )
            ans = None
            while True:
                try:
                    cid, f = gen.send(ans)
                except StopIteration as done:
                    return done.value
                ans = inference.numpy_predict(inference._team(cid, True)[f[0]], f)

        r1 = run_once()
        r2 = run_once()
        self.assertEqual(r1, r2)

    @unittest.skipUnless(HAS_TORCH, "PyTorch not on PYTHONPATH")
    def test_league_train_with_expected_combat_crn_and_micro_solver(self):
        from rl.east_v3.league import LeagueV3

        with TemporaryDirectory() as tmp:
            league = LeagueV3(tmp, seed=77)
            league.train(
                "strategy",
                games=4,
                cid="GER",
                opponent="dt_balanced",
                combat_mode="expected",
                use_crn=True,
                use_micro_solver=True,
                rao_blackwell=True,
            )
            self.assertEqual(league.steps[("strategy", "GER")], 1)


if __name__ == "__main__":
    unittest.main()
