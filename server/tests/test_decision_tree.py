import unittest
from dataclasses import replace

from server.warroom_server.ai.decision import Decision
from server.warroom_server.ai.decision_tree import (
    PROFILES,
    DecisionTreeOpponent,
    play_eastern_front_match,
)
from server.warroom_server.game.combat_session import open_combat_session
from server.warroom_server.game.engine import GameEngine
from server.warroom_server.game.models import Resources, Unit
from server.warroom_server.game.phases import Phase
from server.warroom_server.transport import ClientSession


class DecisionTreeOpponentTests(unittest.TestCase):
    def _new_eastern_front(self):
        client = ClientSession("human-1")
        client.handle_message({"type": "start_solo", "country_id": "GER"})
        return client.engine

    def test_all_profiles_produce_valid_round1_plans_and_rail_mobilization(self) -> None:
        for preset in PROFILES:
            eng = self._new_eastern_front()
            bot = DecisionTreeOpponent.from_preset(preset, seed=42)
            for cid in ("GER", "SOV"):
                dec = Decision(eng.state, cid)
                plan = bot.decide(dec)
                validated = dec.submit(GameEngine(eng.state), plan)
                self.assertIn("oil_bid", validated)
                self.assertIn("orders", validated)
                self.assertGreater(len(validated["orders"]), 0, f"{preset}/{cid} should mobilize units")

    def test_opening_reserves_orders_for_air_and_reinforcements(self) -> None:
        state = self._new_eastern_front().state
        for cid in ("GER", "SOV"):
            plan = Decision(state, cid).offline()
            self.assertGreaterEqual(plan["oil_bid"], 3)
            orders = plan["orders"]
            self.assertEqual(len({o["unit_id"] for o in orders}), len(orders))
            self.assertLessEqual(len(orders), 9)
            self.assertNotIn("reorg", plan)
            strikes = set()
            support = set()
            reserves = set()
            for order in orders:
                u = state.units[cid, order["unit_id"]]
                dst = order["to_tile_id"]
                if u.unit_type == "air_force":
                    support.add(dst)
                elif dst in state.countries[cid].tile_ids:
                    reserves.add(dst)
                else:
                    strikes.add(dst)
            self.assertTrue(strikes & support)
            self.assertTrue(reserves)

    def test_threatened_capital_keeps_garrison_and_calls_neighbors(self) -> None:
        state = self._new_eastern_front().state
        units = {
            ("GER", "1"): Unit("1", "G1", "army", {"inf": 2}, False),
            ("GER", "2"): Unit("2", "G4", "army", {"inf": 3, "arm": 2}, False),
            ("GER", "3"): Unit("3", "G5", "air_force", {"ftr": 2}, False),
            ("SOV", "4"): Unit("4", "G8", "army", {"inf": 3, "art": 1, "arm": 2}, False),
            ("SOV", "5"): Unit("5", "G7", "army", {"inf": 3}, False),
        }
        plan = Decision(replace(state, units=units), "GER").offline()
        orders = {o["unit_id"]: o["to_tile_id"] for o in plan["orders"]}
        self.assertNotIn("1", orders)
        self.assertEqual(orders["2"], "G1")
        self.assertEqual(orders["3"], "G1")

    def test_breakthrough_prioritizes_capital_without_sacrificing_lone_scout(self) -> None:
        state = self._new_eastern_front().state
        units = {
            ("GER", "1"): Unit("1", "R5", "army", {"inf": 1}, False),
            ("SOV", "2"): Unit("2", "R1", "army", {"inf": 3, "art": 1, "arm": 3}, False),
        }
        first = Decision(replace(state, units=units), "GER").offline()
        self.assertNotIn("R1", [o["to_tile_id"] for o in first["orders"]])
        units["GER", "3"] = Unit("3", "R7", "army", {"art": 1, "arm": 5}, False)
        second = Decision(replace(state, units=units), "GER").offline()
        self.assertEqual([o["to_tile_id"] for o in second["orders"]], ["R1", "R1"])

    def test_planning_does_not_read_current_bid_or_roll_tie_breaks(self) -> None:
        import random

        state = self._new_eastern_front().state
        expected = Decision(state, "GER").offline()
        before = random.getstate()
        for bid in (0, expected["oil_bid"]):
            pending = replace(state, planning_bids={"SOV": bid}, planning_orders={"SOV": []})
            self.assertEqual(Decision(pending, "GER").offline(), expected)
        self.assertEqual(random.getstate(), before)

    def test_decisive_air_support_and_surface_cap(self) -> None:
        from server.warroom_server.game.combat_session import LAND_SLOTS, MAX_DICE_PER_STAGE

        state = self._new_eastern_front().state
        units = {
            ("GER", "1"): Unit("1", "G1", "army", {"inf": 5, "arm": 3}, False),
            ("GER", "2"): Unit("2", "G1", "army", {"art": 2}, False),
            ("GER", "3"): Unit("3", "G5", "air_force", {"ftr": 3, "bmr": 1}, False),
            ("SOV", "4"): Unit("4", "G1", "army", {"inf": 2, "art": 4, "arm": 2}, False),
        }
        st = replace(state, units=units)
        orders = Decision(st, "GER").offline()["orders"]
        self.assertIn({"unit_id": "3", "to_tile_id": "G1"}, orders)
        units["GER", "3"] = replace(units["GER", "3"], tile_id="G1")
        battle = replace(st, combat_sessions={"G1": open_combat_session("G1", st.tiles["G1"], units)},
                         round_state=replace(st.round_state, phase=Phase.COMBAT))
        decision = Decision(battle, "GER", "G1")
        stances = decision.validate(decision.offline())["stances"]
        dice = sum(slot["surface"] * stances.get(slot["troop"], {}).get(slot["stance"], 0)
                   for slot in LAND_SLOTS if slot["surface_label"] == "对地")
        self.assertEqual(dice, MAX_DICE_PER_STAGE)
        self.assertEqual(stances["inf"], {"防御": 5})
        self.assertEqual(stances["arm"], {"进攻": 1, "防御": 2})

    def test_raid_exposed_production_but_avoid_heavy_flak(self) -> None:
        state = self._new_eastern_front().state
        units = {("GER", "11"): Unit("11", "G1", "air_force", {"bmr": 1}, False)}
        st = replace(state, units=units, pending_deployments={"SOV": {"R4": {"arm": 2}}})
        raid = {"unit_id": "11", "to_tile_id": "R4"}
        self.assertIn(raid, Decision(st, "GER").offline()["orders"])
        protected = {**units, ("SOV", "1"): Unit("1", "R4", "army", {"art": 3}, False)}
        self.assertNotIn(raid, Decision(replace(st, units=protected), "GER").offline()["orders"])

    def test_surplus_aircraft_cover_secondary_battle(self) -> None:
        state = self._new_eastern_front().state
        units = {
            ("GER", "1"): Unit("1", "G1", "army", {"arm": 8}, False),
            ("GER", "2"): Unit("2", "G1", "army", {"arm": 8}, False),
            ("SOV", "3"): Unit("3", "G1", "army", {"inf": 6}, False),
            ("GER", "4"): Unit("4", "G4", "air_force", {"ftr": 3}, False),
            ("GER", "5"): Unit("5", "G6", "army", {"inf": 2}, False),
            ("SOV", "6"): Unit("6", "G6", "army", {"inf": 3}, False),
        }
        orders = Decision(replace(state, units=units), "GER").offline()["orders"]
        self.assertIn({"unit_id": "4", "to_tile_id": "G6"}, orders)

    def test_pinned_stacks_share_one_mobile_surplus(self) -> None:
        state = self._new_eastern_front().state
        units = {
            ("GER", "1"): Unit("1", "G7", "army", {"inf": 3}, False),
            ("GER", "2"): Unit("2", "G7", "army", {"art": 1, "arm": 2}, False),
            ("SOV", "3"): Unit("3", "G7", "army", {"inf": 4}, False),
        }
        plan = Decision(replace(state, units=units), "GER").offline()
        self.assertEqual(len(plan["orders"]), 1)

    def test_bomber_is_escorted_against_fighters(self) -> None:
        state = self._new_eastern_front().state
        units = {
            ("GER", "1"): Unit("1", "G1", "air_force", {"bmr": 1}, False),
            ("GER", "2"): Unit("2", "G1", "air_force", {"ftr": 2}, False),
            ("SOV", "3"): Unit("3", "R4", "air_force", {"ftr": 1}, False),
        }
        st = replace(state, units=units, pending_deployments={"SOV": {"R4": {"arm": 2}}})
        plan = Decision(st, "GER").offline()
        self.assertEqual({o["unit_id"] for o in plan["orders"] if o["to_tile_id"] == "R4"}, {"1", "2"})

    def test_air_reserve_rebases_toward_front_without_flying_into_flak(self) -> None:
        from server.warroom_server.ai.manager import _pick_air_landing_tile

        state = self._new_eastern_front().state
        units = {
            ("SOV", "1"): Unit("1", "R5", "army", {"inf": 2}, False),
            ("SOV", "2"): Unit("2", "R13", "air_force", {"ftr": 2}, False),
            ("GER", "3"): Unit("3", "G6", "army", {"art": 3, "arm": 3}, False),
            ("GER", "4"): Unit("4", "G7", "army", {"art": 3, "arm": 3}, False),
        }
        st = replace(state, units=units)
        plan = Decision(st, "SOV").offline()
        dest = next(o["to_tile_id"] for o in plan["orders"] if o["unit_id"] == "2")
        self.assertIn(dest, state.countries["SOV"].tile_ids)
        self.assertNotEqual(dest, "R13")
        self.assertEqual(_pick_air_landing_tile(st, "SOV", ["R1", dest], staging=dest), dest)
        self.assertEqual(_pick_air_landing_tile(st, "SOV", ["R1", "R5"], staging="R5"), "R1")

    def test_combat_pure_air_raid_and_zero_air_branches(self) -> None:
        eng = self._new_eastern_front()
        bot = DecisionTreeOpponent.from_preset("balanced", seed=1)

        # 1. Pure enemy air raid (enemy has 1 bmr, 0 land units) -> all defenders switch to AA!
        tid = "G4"
        units = {
            ("GER", "1"): Unit("1", tid, "army", {"inf": 2, "art": 2, "arm": 2}, False),
            ("GER", "2"): Unit("2", tid, "air_force", {"ftr": 2}, False),
            ("SOV", "3"): Unit("3", tid, "air_force", {"bmr": 1}, False),
        }
        sess = open_combat_session(tid, eng.state.tiles[tid], units)
        st = replace(
            eng.state,
            units=units,
            combat_sessions={tid: sess},
            round_state=replace(eng.state.round_state, phase=Phase.COMBAT),
        )
        ans = bot.decide(Decision(st, "GER", tid))
        self.assertEqual(ans["stances"]["ftr"], {"制空": 2})
        self.assertEqual(ans["stances"]["art"], {"防空": 2})
        self.assertEqual(ans["stances"]["arm"], {"防御": 2})
        self.assertEqual(ans["stances"]["inf"], {"防御": 2})

        # 2. Zero enemy air -> all ftr and art go surface!
        units_no_air = {
            ("GER", "1"): Unit("1", tid, "army", {"inf": 3, "art": 2, "arm": 2}, False),
            ("GER", "2"): Unit("2", tid, "air_force", {"ftr": 2}, False),
            ("SOV", "3"): Unit("3", tid, "army", {"inf": 4, "arm": 2}, False),
        }
        sess2 = open_combat_session(tid, eng.state.tiles[tid], units_no_air)
        st2 = replace(
            eng.state,
            units=units_no_air,
            combat_sessions={tid: sess2},
            round_state=replace(eng.state.round_state, phase=Phase.COMBAT),
        )
        ans2 = bot.decide(Decision(st2, "GER", tid))
        self.assertEqual(ans2["stances"]["ftr"], {"对地": 2})
        self.assertEqual(ans2["stances"]["art"], {"对地": 2})

    def test_production_avoids_artillery_spam_and_protects_armor_from_bomber(self) -> None:
        eng = self._new_eastern_front()
        bot = DecisionTreeOpponent.from_preset("balanced", seed=7)
        # Put a Soviet bomber in R5 (2 tiles from G4, 3 tiles from G1) and strip G4 AA.
        units = {
            k: u
            for k, u in eng.state.units.items()
            if not (k[0] == "GER" and u.tile_id == "G4")
        }
        units[("SOV", "99")] = Unit("99", "R5", "air_force", {"bmr": 1}, False)
        ger = replace(eng.state.countries["GER"], stockpile=Resources(oil=4, iron=8, osr=12))
        st = replace(
            eng.state,
            units=units,
            countries={**eng.state.countries, "GER": ger},
            round_state=replace(eng.state.round_state, phase=Phase.PRODUCTION),
        )
        dec = Decision(st, "GER")
        prod = bot.decide(dec)
        validated = dec.submit(GameEngine(st), prod)
        # Armor must be prioritized over artillery, and placed in safe capital G1 instead of exposed G4.
        self.assertGreaterEqual(validated["units"].get("arm", 0), 3)
        self.assertLessEqual(validated["units"].get("art", 0), 2)
        self.assertEqual(prod["allocations"].get("G4", {}).get("arm", 0), 0)
        self.assertGreaterEqual(prod["allocations"].get("G1", {}).get("arm", 0), 3)

    def test_oil_bid_adapts_to_zero_bid_opponent_memory(self) -> None:
        eng = self._new_eastern_front()
        bot = DecisionTreeOpponent.from_preset("balanced", seed=3)
        mem = {"bids": [{"r": 1, "GER": 0, "SOV": 1}, {"r": 2, "GER": 0, "SOV": 2}]}
        dec = Decision(eng.state, "SOV", memory=mem)
        plan = bot.decide(dec)
        # Against a 0-bid GER, SOV must not overbid 4-5 oil.
        self.assertLessEqual(plan["oil_bid"], 1)

    def test_headless_eastern_front_self_play_completes_cleanly(self) -> None:
        res_vs_offline = play_eastern_front_match(
            DecisionTreeOpponent.from_preset("balanced", seed=11),
            None,
            max_rounds=8,
        )
        self.assertIn(res_vs_offline["winner"], ("axis", "allies", "draw", "timeout"))
        self.assertGreaterEqual(res_vs_offline["round"], 2)

        res_dt_vs_dt = play_eastern_front_match(
            DecisionTreeOpponent.from_preset("blitz", seed=12),
            DecisionTreeOpponent.from_preset("fortress", seed=13),
            max_rounds=8,
        )
        self.assertIn(res_dt_vs_dt["winner"], ("axis", "allies", "draw", "timeout"))
        self.assertGreaterEqual(res_dt_vs_dt["round"], 2)


if __name__ == "__main__":
    unittest.main()
