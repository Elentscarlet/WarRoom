import unittest
from dataclasses import replace

from server.warroom_server.game.economy import settle_economy
from server.warroom_server.game.models import Country, CountryStatus, Resources, Tile
from server.warroom_server.game.phases import OfficerAssignments, Phase, RoundState


class EconomyTests(unittest.TestCase):
    def setUp(self):
        self.state = RoundState(OfficerAssignments("host"))
        self.country = Country(
            "player", CountryStatus.START, Resources(9, 9, 9), [], ["C1"], 10,
            stockpile=Resources(4, 5, 6),
        )
        self.tile = Tile(
            "C1", [], 0, Resources(3, 2, 1), True, False,
            conflict_production=Resources(1, 1, 0),
        )

    def test_income_adds_to_stockpile_and_advances_once(self):
        result = settle_economy(
            self.state, {"country": self.country}, {"C1": self.tile}, "host",
            expected_round=1,
        )
        updated = result.countries["country"]
        self.assertEqual(updated.income, Resources(3, 2, 1))
        self.assertEqual(updated.stockpile, Resources(7, 7, 7))
        self.assertEqual(self.country.stockpile, Resources(4, 5, 6))
        self.assertEqual(result.round_state.phase, Phase.PLANNING)
        with self.assertRaises(ValueError):
            settle_economy(result.round_state, result.countries, {"C1": self.tile}, "host",
                           expected_round=1)

    def test_conflict_and_recovered_tile(self):
        for conflict, expected in [(True, Resources(1, 1, 0)), (False, Resources(3, 2, 1))]:
            with self.subTest(conflict=conflict):
                result = settle_economy(
                    self.state, {"country": self.country},
                    {"C1": replace(self.tile, in_conflict=conflict)}, "host", expected_round=1,
                )
                self.assertEqual(result.countries["country"].income, expected)

    def test_depleted_original_owner_and_oil_restriction(self):
        countries = {
            "current": replace(self.country, can_gain_oil=False),
            "original": replace(self.country, tile_ids=["C2"], is_collapsed=True),
        }
        tiles = {
            "C1": replace(self.tile, original_country_id="original"),
            "C2": replace(self.tile, id="C2"),
        }
        result = settle_economy(self.state, countries, tiles, "host", expected_round=1)
        self.assertEqual(result.countries["current"].income, Resources(0, 1, 0))
        self.assertEqual(result.countries["original"].income, Resources(0, 0, 0))

    def test_invalid_claims_and_missing_conflict_values_are_rejected(self):
        normal_tiles = {"C1": self.tile}
        cases = [
            ({"country": self.country}, {}),
            ({"country": self.country, "other": self.country}, normal_tiles),
            ({"country": self.country}, {"C1": replace(self.tile, is_sea=True)}),
            ({"country": self.country},
             {"C1": replace(self.tile, in_conflict=True, conflict_production=None)}),
        ]
        for countries, tiles in cases:
            with self.subTest(countries=countries, tiles=tiles), self.assertRaises(ValueError):
                settle_economy(self.state, countries, tiles, "host", expected_round=1)
        self.assertEqual(self.country.stockpile, Resources(4, 5, 6))

    def test_unauthorized_player_cannot_settle(self):
        with self.assertRaises(PermissionError):
            settle_economy(self.state, {"country": self.country}, {"C1": self.tile}, "guest",
                           expected_round=1)
