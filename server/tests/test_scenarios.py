import json
import unittest
from dataclasses import replace

from server.warroom_server.game.economy import settle_economy
from server.warroom_server.game.models import Resources
from server.warroom_server.game.phases import OfficerAssignments, Phase
from server.warroom_server.game.production import assign_production_unit, discard_production_unit
from server.warroom_server.game.refit import deploy_create_unit
from server.warroom_server.scenarios import DATA_DIR, load_setup


class PacificAdjacencyTests(unittest.TestCase):
    def test_land_and_sea_links_are_bidirectional(self):
        for scenario in ("war_in_the_pacific", "global_war"):
            path = DATA_DIR / f"{scenario}.json"
            players = dict.fromkeys(json.loads(path.read_text(encoding="utf-8-sig"))["countries"], "p1")
            tiles = load_setup(players, OfficerAssignments("p1"), scenario_path=path).tiles
            for a, b in (("J5", "J6"), ("P-13", "P-17"), ("P-4", "P-9")):
                with self.subTest(scenario=scenario, edge=(a, b)):
                    self.assertEqual(tiles[a].neighbor_ids.count(b), 1)
                    self.assertEqual(tiles[b].neighbor_ids.count(a), 1)


class NavalProductionTests(unittest.TestCase):
    def test_ports_outside_scenario_reject_ships_but_allow_infantry(self):
        for scenario, cid, tid in [
            ("eastern_front", "SOV", "R16"),
            ("war_in_europe", "SOV", "R16"),
            ("war_in_the_pacific", "USA", "U2"),
        ]:
            with self.subTest(scenario=scenario, tile=tid):
                path = DATA_DIR / f"{scenario}.json"
                players = dict.fromkeys(json.loads(path.read_text(encoding="utf-8-sig"))["countries"], "p1")
                setup = load_setup(players, OfficerAssignments("p1"), scenario_path=path)
                state = replace(setup.round_state, phase=Phase.PRODUCTION)
                pool = {cid: {"CR": 1, "inf": 1}}
                with self.assertRaisesRegex(ValueError, "enabled sea region"):
                    assign_production_unit(state, setup.countries, setup.tiles, pool, {}, cid, tid, "CR")
                _, pending = assign_production_unit(state, setup.countries, setup.tiles, pool, {}, cid, tid, "inf")
                self.assertEqual(pending[cid][tid], {"inf": 1})

    def test_ship_deploys_to_active_port_sea(self):
        setup = load_setup({"GER": "p1", "SOV": "p2"}, OfficerAssignments("p1"))
        _, pending = assign_production_unit(
            replace(setup.round_state, phase=Phase.PRODUCTION), setup.countries,
            setup.tiles, {"GER": {"CR": 1}}, {}, "GER", "G1", "CR",
        )
        _, units, remaining = deploy_create_unit(
            replace(setup.round_state, phase=Phase.REFIT_DEPLOY), setup.countries,
            setup.units, pending, "GER", "G1", {"CR": 1}, tiles=setup.tiles,
        )
        new_key, = units.keys() - setup.units.keys()
        self.assertEqual(units[new_key].tile_id, "A-5")
        self.assertFalse(remaining["GER"])

    def test_discard_production_unit_clears_unassignable_pool(self):
        setup = load_setup({"GER": "p1", "SOV": "p2"}, OfficerAssignments("p1"))
        prod_round = replace(setup.round_state, phase=Phase.PRODUCTION)
        pool = {"GER": {"CR": 2, "inf": 1}}
        pool1 = discard_production_unit(prod_round, pool, "GER", "CR", 1)
        self.assertEqual(pool1["GER"], {"CR": 1, "inf": 1})
        pool2 = discard_production_unit(prod_round, pool1, "GER", "CR", 1)
        self.assertEqual(pool2["GER"], {"inf": 1})
        with self.assertRaises(ValueError):
            discard_production_unit(prod_round, pool2, "GER", "CR", 1)
        with self.assertRaises(ValueError):
            discard_production_unit(setup.round_state, pool2, "GER", "inf", 1)


class InitialDeploymentTests(unittest.TestCase):
    def test_soviet_r7_garrison_across_scenarios(self):
        for scenario in ("eastern_front", "war_in_europe", "global_war", "war_in_the_pacific"):
            with self.subTest(scenario=scenario):
                path = DATA_DIR / f"{scenario}.json"
                players = dict.fromkeys(json.loads(path.read_text(encoding="utf-8-sig"))["countries"], "p1")
                setup = load_setup(players, OfficerAssignments("p1"), scenario_path=path)
                garrison = {key: u.strength for key, u in setup.units.items() if u.tile_id == "R7"}
                if scenario == "war_in_the_pacific":
                    self.assertNotIn("R7", setup.tiles)
                    self.assertEqual(garrison, {})
                else:
                    self.assertEqual(garrison, {("SOV", "21"): {"inf": 3, "arm": 1}})


class EasternFrontTests(unittest.TestCase):
    def test_setup_and_first_economy_phase(self):
        setup = load_setup({"GER": "p1", "SOV": "p2"}, OfficerAssignments("p1"))
        self.assertEqual(setup.scenario_id, "eastern_front")
        self.assertEqual(len(setup.tiles), 28)
        self.assertEqual(len(setup.units), 25)
        self.assertIn("G6", setup.countries["GER"].tile_ids)
        self.assertIn("R2", setup.countries["SOV"].tile_ids)
        self.assertEqual(setup.units["GER", "01"].tile_id, "A-5")
        self.assertEqual(setup.units["SOV", "01"].tile_id, "A-4")
        self.assertEqual(setup.round_state.phase, Phase.ECONOMY)

        result = settle_economy(
            setup.round_state, setup.countries, setup.tiles, "p1", expected_round=1
        )
        self.assertEqual(result.round_state.phase, Phase.PLANNING)
        self.assertEqual(result.countries["GER"].stockpile, Resources(4, 8, 13))
        self.assertEqual(result.countries["SOV"].stockpile, Resources(6, 6, 11))

    def test_player_assignments_must_match_scenario(self):
        with self.assertRaises(ValueError):
            load_setup({"GER": "p1"}, OfficerAssignments("p1"))
        with self.assertRaises(ValueError):
            load_setup({"GER": "p1", "SOV": "p2"}, OfficerAssignments("spectator"))
