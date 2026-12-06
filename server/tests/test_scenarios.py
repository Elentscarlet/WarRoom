import unittest

from server.warroom_server.game.economy import settle_economy
from server.warroom_server.game.models import Resources
from server.warroom_server.game.phases import OfficerAssignments, Phase
from server.warroom_server.scenarios import load_setup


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
