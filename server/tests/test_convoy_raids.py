"""Coastal and trans-ocean convoy raids, including split command allocations."""
import json
import unittest
from dataclasses import replace
from unittest.mock import patch

from server.warroom_server.game.engine import GameEngine
from server.warroom_server.game.models import Convoy, Resources, Unit, UnitType
from server.warroom_server.game.phases import OfficerAssignments, Phase
from server.warroom_server.game.save_load import deserialize_match_state, serialize_match_state
from server.warroom_server.transport import ClientSession, Room


ROLL = "server.warroom_server.game.engine.choice"


class ConvoyRaidTests(unittest.TestCase):
    def setUp(self):
        engine = GameEngine.from_scenario({"GER": "g", "SOV": "s"}, OfficerAssignments("g"))
        engine.settle_economy("g", expected_round=1)
        self.initial = engine.state

    def battle(self, units, *, captured=False):
        countries = {}
        for cid, country in self.initial.countries.items():
            owned = list(country.tile_ids)
            if captured:
                if cid == "GER":
                    owned.remove("G9")
                else:
                    owned.append("G9")
            countries[cid] = replace(country, tile_ids=owned, stockpile=Resources(10, 10, 10),
                                     unit_ids=[uid for c, uid in units if c == cid])
        eng = GameEngine(replace(self.initial, countries=countries, units=units))
        for cid in countries:
            eng.submit_planning(cid, 0, [])
        while eng.state.turn_order_picker_queue:
            eng.pick_turn_order_slot("g", eng.state.turn_order_picker_queue[0], eng.state.turn_order.index(None))
        self.assertEqual(eng.state.round_state.phase, Phase.COMBAT)
        return eng

    def test_g9_capture_and_reload(self):
        fleet = {("GER", "01"): Unit("01", "A-5", UnitType.NAVY, {"CR": 2, "SS": 1}, used=False)}
        self.assertFalse(self.battle(fleet).state._compute_pending_sea_raids())
        eng = self.battle(fleet, captured=True)
        s = eng.state
        # A bomb disables the port advantage, not the linked convoy.
        eng = GameEngine(replace(s, tiles={**s.tiles, "G9": replace(s.tiles["G9"], port_usable=False)}))
        raid, = eng.state._compute_pending_sea_raids()
        self.assertEqual(raid["dice_count"], 3)
        self.assertEqual(raid["targets"][0]["id"], "port:G9")
        self.assertEqual(raid["target_countries"], ["SOV"])
        with self.assertRaises(ValueError):
            eng.finish_combat_phase("g")
        with patch(ROLL, side_effect=["blue", "blue", "black"]):
            result = eng.execute_sea_raid("A-5")
        self.assertEqual(result.countries["SOV"].stockpile, Resources(10, 9, 10))
        restored, _ = deserialize_match_state(json.loads(json.dumps(serialize_match_state(result))))
        self.assertFalse(restored._compute_pending_sea_raids())
        self.assertEqual(restored.completed_sea_raids, result.completed_sea_raids)
        with self.assertRaises(ValueError):
            GameEngine(restored).execute_sea_raid("A-5")
        self.assertFalse(GameEngine(restored).finish_combat_phase("g").raided_sea_tiles)

    def test_two_ports_same_owner_split_or_concentrate(self):
        eng = self.battle({
            ("SOV", "01"): Unit("01", "A-5", UnitType.NAVY, {"CR": 2}, used=False),
            ("SOV", "02"): Unit("02", "A-5", UnitType.AIR_FORCE, {"ftr": 1}, used=False),
        })
        initial = eng.state
        with patch(ROLL, side_effect=["blue", "white", "red"]):
            result = eng.execute_sea_raid("A-5", assignments={"SOV:01": "port:G9", "SOV:02": "port:G1"})
        self.assertEqual(result.countries["GER"].stockpile, Resources(9, 9, 10))
        self.assertEqual([r["dice_count"] for r in result.completed_sea_raids], [2, 1])
        self.assertEqual(len(result.battle_reports), 2)
        self.assertFalse(result._compute_pending_sea_raids())
        with patch(ROLL, side_effect=["blue", "blue", "red"]):
            result = GameEngine(initial).execute_sea_raid(
                "A-5", assignments={"SOV:01": "port:G9", "SOV:02": "port:G9"})
        self.assertEqual(result.countries["GER"].stockpile, Resources(10, 9, 10))
        self.assertEqual(len(result.completed_sea_raids), 1)
        self.assertEqual(result.completed_sea_raids[0]["dice_count"], 3)
        self.assertFalse(result._compute_pending_sea_raids())

    def test_carrier_fighters_independent_and_invalid_orders_atomic(self):
        fighter = Unit("21", "A-5", UnitType.AIR_FORCE, {"ftr": 2}, used=False, is_carrier_air=True)
        eng = self.battle({("SOV", "21"): fighter})
        before = eng.state
        with patch(ROLL) as roll:
            for assignments in ({}, {"SOV:21:1": "port:G1"},
                                {"SOV:21:1": "port:G9", "SOV:21:2": "port:R4"},
                                {"SOV:21:1": "port:G1", "SOV:21:2": ["port:G9", "port:G1"]}):
                with self.assertRaises(ValueError):
                    eng.execute_sea_raid("A-5", assignments=assignments)
                self.assertIs(eng.state, before)
            roll.assert_not_called()
        with patch(ROLL, side_effect=["white", "black"]):
            result = eng.execute_sea_raid(
                "A-5", assignments={"SOV:21:1": "port:G1", "SOV:21:2": "port:G9"})
        self.assertEqual([r["dice_count"] for r in result.completed_sea_raids], [1, 1])
        self.assertEqual(result.countries["GER"].stockpile, Resources(10, 9, 10))

    def test_transport_does_not_defend_but_starting_aircraft_does(self):
        air = Unit("12", "A-5", UnitType.AIR_FORCE, {"ftr": 1}, used=False)
        raiders = {("GER", "12"): air}
        eng = self.battle({**raiders, ("SOV", "11"): Unit("11", "A-5", UnitType.ARMY, {"inf": 2}, used=False)},
                          captured=True)
        self.assertTrue(eng.state._compute_pending_sea_raids())
        eng = self.battle({**raiders, ("SOV", "12"): air}, captured=True)
        self.assertIn("A-5", eng.state.combat_start_contested_sea_tiles)
        after = replace(eng.state, units=raiders,
                        tiles={**eng.state.tiles, "A-5": replace(eng.state.tiles["A-5"], in_conflict=False)})
        self.assertFalse(after._compute_pending_sea_raids())

    def test_multiplayer_one_fleet_cannot_hit_both_convoys(self):
        eng = self.battle({("SOV", "01"): Unit("01", "A-5", UnitType.NAVY, {"CR": 2}, used=False)})
        host, attacker = ClientSession("g"), ClientSession("s")
        host.room = attacker.room = Room("test", "g", engine=eng)
        message = dict(type="execute_sea_raid", sea_tile_id="A-5", assignments={"SOV:01": "port:G9"})
        with self.assertRaises(PermissionError):
            host.handle_message(message)
        with patch(ROLL, side_effect=["blue", "red"]):
            attacker.handle_message(message)
        self.assertEqual(eng.state.countries["GER"].stockpile, Resources(10, 9, 10))
        self.assertEqual(len(eng.state.completed_sea_raids), 1)
        with self.assertRaises(ValueError):
            attacker.handle_message(message)

    def test_coastal_and_ocean_targets_have_distinct_ids_and_independent_caps(self):
        eng = self.battle({("SOV", "01"): Unit("01", "A-5", UnitType.NAVY, {"SS": 1}, used=False),
                           ("SOV", "02"): Unit("02", "A-5", UnitType.NAVY, {"CR": 1}, used=False)})
        s = eng.state
        ocean = Convoy("GER", "A-5", Resources(1, 1, 1))
        tiles = {**s.tiles, "A-5": replace(s.tiles["A-5"], convoys=(ocean,)),
                 "G1": replace(s.tiles["G1"], in_conflict=True)}
        eng = GameEngine(replace(s, tiles=tiles))
        with patch(ROLL, side_effect=["red", "red"]):
            result = eng.execute_sea_raid(
                "A-5", assignments={"SOV:01": "port:G1", "SOV:02": "convoy:GER:0"})
        self.assertEqual(result.countries["GER"].stockpile, Resources(9, 10, 10))
        self.assertEqual([r["total_losses"]["oil"] for r in result.completed_sea_raids], [0, 1])
