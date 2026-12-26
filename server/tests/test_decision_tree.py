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
