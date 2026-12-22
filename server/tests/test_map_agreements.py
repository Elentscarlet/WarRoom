import json
import unittest
from dataclasses import replace

from server.warroom_server.game.engine import GameEngine
from server.warroom_server.game.models import CountryStatus, Unit, UnitType
from server.warroom_server.game.morale import resolve_morale
from server.warroom_server.game.movement import allied_restrictions, find_usable_railway_path
from server.warroom_server.game.phases import OfficerAssignments, Phase
from server.warroom_server.game.refit import valid_air_landing_tiles
from server.warroom_server.game.save_load import deserialize_match_state, serialize_match_state
from server.warroom_server.scenarios import DATA_DIR
from server.warroom_server.transport import ClientSession


class MapAgreements(unittest.TestCase):
    def setUp(self):
        path = DATA_DIR / "global_war.json"
        players = dict.fromkeys(json.loads(path.read_text(encoding="utf-8"))["countries"], "p1")
        state = GameEngine.from_scenario(players, OfficerAssignments("p1"), scenario_path=path).state
        self.s = replace(state, round_state=replace(state.round_state, phase=Phase.MOVEMENT),
                         turn_order=tuple(players), movement_order_states={"GER": ("pending",)},
                         planning_orders={"GER": [{"unit_id": "72", "to_tile_id": "N11"}]})

    def move(self, cid, uid, dest):
        order = {"unit_id": uid, "to_tile_id": dest}
        engine = GameEngine(replace(self.s, planning_orders={cid: [order]}, movement_order_states={cid: ("pending",)},
                                    movement_turn_index=self.s.turn_order.index(cid)))
        engine.execute_movement_order("p1", cid, 0)
        return engine

    def test_rail_ports_and_old_save(self):
        s = self.s
        self.assertIn("J6", s.tiles["J5"].neighbor_ids)
        self.assertNotIn("J6", s.railways["J5"])
        self.assertNotIn("J5", s.railways["J6"])
        self.assertEqual(set(s.railways["J7"]), {"J6", "J8", "J9"})
        for goal in ("J8", "J9"):
            self.assertTrue(find_usable_railway_path("J6", goal, "JPN", s.countries,
                                                    s.tiles, s.units, s.railways))
        save = serialize_match_state(s)
        raw = save["state"]
        raw["railways"].pop("J7")
        raw["tiles"]["P-4"]["neighbor_ids"].remove("P-9")
        raw["tiles"]["T1"]["ports"] = []
        restored, _ = deserialize_match_state(save)
        self.assertIn("P-9", restored.tiles["P-4"].neighbor_ids)
        self.assertEqual(restored.railways["J7"], s.railways["J7"])
        for land, sea in [("N11", "M-1"), ("G3", "M-1"), ("B3", "M-1"), ("B18", "I-1"),
                          ("N15", "I-1"), ("T1", "M-2"), ("G5", "M-4")]:
            self.assertEqual([p.sea_tile for p in restored.tiles[land].ports].count(sea), 1)

    def test_invasion_choice_and_stress(self):
        engine = self.move("GER", "72", "N11")
        pending = engine.state.neutral_choice
        self.assertEqual(pending["tile_id"], "N11")
        self.assertFalse(engine.state.tiles["N11"].neutral_invaded)
        self.assertEqual(engine.state.countries["GER"].stress, 0)
        engine = GameEngine(deserialize_match_state(serialize_match_state(engine.state))[0])
        with self.assertRaises(ValueError):
            engine.choose_neutral_defender("p1", pending["actor"], "ITA")
        client = ClientSession("p1")
        client.engine = engine
        with self.assertRaises(ValueError):
            client.handle_message({"type": "skip_movement_order", "country_id": "GER", "order_index": 0})
        result = client.handle_message({"type": "choose_neutral_defender", "defender": "USA",
                                        "version": engine.state.version})
        self.assertEqual(result["state"]["countries"]["GER"]["stress"], 1)
        s = engine.state
        self.assertFalse(s.neutral_choice)
        self.assertTrue(s.tiles["N11"].neutral_invaded)
        self.assertIn("N11", s.countries["USA"].tile_ids)
        self.assertEqual(s.countries["GER"].stress, 1)
        self.assertNotIn("GER", s.round_extra_stress)
        self.assertEqual([cid for cid, uid in s.round_neutral_defense_units], ["USA", "USA"])
        self.assertTrue(s.tiles["N11"].in_conflict)
        self.s = replace(s, round_state=self.s.round_state, movement_order_states={})
        self.s.units["GER", "48"].tile_id = "G3"
        again = self.move("GER", "48", "N11").state
        self.assertEqual(again.countries["GER"].stress, 1)
        self.assertFalse(again.neutral_choice)
        # Corrupted neutral_choice shapes must raise ValueError, not TypeError.
        for bad in (["not-a-dict"], {"tile_id": "N11", "actor": "USA", "options": [{"bad": 1}],
                                    "invader": "GER", "order_index": 0,
                                    "leave_strength": None, "leave_by_tile": None}):
            save = serialize_match_state(self.move("GER", "72", "N11").state)
            save["state"]["neutral_choice"] = bad
            with self.assertRaises(ValueError):
                deserialize_match_state(save)

    def test_restrictions_and_axis_exception(self):
        s = self.s
        for cid, target in (("SOV", "C1"), ("CHN", "R1"), ("UK", "R1"), ("USA", "R1")):
            start = s.tiles[target].neighbor_ids[0]
            s.units[cid, "999"] = Unit("999", start, UnitType.ARMY, {"inf": 1}, False)
            self.assertEqual(self.move(cid, "999", target).state.movement_log[-1]["reason"],
                             "allied_restriction")
            s.units[cid, "999"] = air = Unit("999", start, UnitType.AIR_FORCE, {"ftr": 1}, False)
            self.assertEqual(self.move(cid, "999", target).state.movement_log[-1]["status"], "moved")
            self.assertNotIn(target, valid_air_landing_tiles(air, cid, s.countries, s.tiles, s.units))
        s.units["GER", "48"].tile_id = "R1"
        land, air = allied_restrictions(s.countries, s.tiles, s.units)
        self.assertNotIn("R1", land["USA"])
        self.assertIn("R1", land["CHN"])
        self.assertIn("G6", air["UK"])
        self.assertNotIn("G6", land["UK"])

    def test_permanent_expiry_and_independence(self):
        s = self.s
        for cid in ("CHN", "SOV"):
            s.countries[cid].status = CountryStatus.SUPPLY_LINES_DISRUPTED
            s.countries[cid].stress = s.countries[cid].pressure_limit
            countries = resolve_morale(s.countries, s.units)
            self.assertTrue(countries[cid].reached_red_zone)
            countries[cid].status = CountryStatus.START
            countries[cid].stress = 0
            s, _ = deserialize_match_state(serialize_match_state(replace(s, countries=countries)))
            land, air = allied_restrictions(s.countries, s.tiles, s.units)
            self.assertNotIn("CHN", land)
            self.assertEqual("UK" in air, cid == "CHN")
            self.assertTrue(s.pact_active)
