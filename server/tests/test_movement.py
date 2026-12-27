import unittest
from dataclasses import replace

from server.warroom_server.game.engine import GameEngine
from server.warroom_server.game.models import Country, CountryStatus, Resources, Tile, Unit, UnitType
from server.warroom_server.game.phases import OfficerAssignments, Phase, RoundState
from server.warroom_server.game.refit import valid_air_landing_tiles
from server.warroom_server.game.state import MatchState


def _make_tile(
    tile_id: str,
    neighbors: list[str],
    *,
    is_sea: bool = False,
    is_impassable: bool = False,
    railway_usable: bool = True,
) -> Tile:
    return Tile(
        id=tile_id,
        neighbor_ids=neighbors,
        victory_points=0,
        base_production=Resources(0, 0, 0),
        can_produce_units=False,
        in_conflict=False,
        is_sea=is_sea,
        is_impassable=is_impassable,
        railway_usable=railway_usable,
    )


def _make_engine(
    tiles: dict[str, Tile],
    units: dict[tuple[str, str], Unit],
    railways: dict[str, tuple[str, ...]],
    turn_order: tuple[str, ...],
    orders: dict[str, list[dict]],
    tile_owners: dict[str, list[str]] | None = None,
) -> GameEngine:
    countries = {}
    for cid in turn_order:
        uids = [uid for (uc, uid) in units if uc == cid]
        countries[cid] = Country(
            player_id="p1",
            status=CountryStatus.START,
            income=Resources(0, 0, 0),
            unit_ids=uids,
            tile_ids=list(tile_owners.get(cid, [])) if tile_owners else [],
            pressure_limit=5,
        )
    state = MatchState(
        version=1,
        scenario_id="test",
        round_state=RoundState(OfficerAssignments("p1"), round_number=1, phase=Phase.MOVEMENT),
        countries=countries,
        tiles=tiles,
        units=units,
        planning_orders=orders,
        turn_order=turn_order,
        railways=railways,
    )
    return GameEngine(state)


class MovementPhaseTests(unittest.TestCase):
    def test_orders_revealed_only_after_country_finishes(self):
        engine = GameEngine.from_scenario({"GER": "p1", "SOV": "p2"}, OfficerAssignments("p1"))
        engine.settle_economy("p1", expected_round=1)
        first = {"unit_id": "01", "to_tile_id": "G1"}
        duplicate = {"unit_id": "01", "to_tile_id": "G9", "country_id": "SOV"}
        other = {"unit_id": "02", "to_tile_id": "G2"}
        engine.submit_planning("GER", 1, [first, duplicate, other])
        state = engine.submit_planning("SOV", 0, [duplicate])
        self.assertEqual(state.planning_orders, {"GER": [first, other], "SOV": [duplicate]})
        view = state.to_snapshot("p2")
        self.assertEqual(view["planning_bids"]["GER"], 1)
        self.assertEqual(view["planning_orders"], {"GER": [], "SOV": [duplicate]})
        self.assertEqual(view["completed_movement_countries"], [])
        engine.pick_turn_order_slot("p1", "GER", 0)
        engine.pick_turn_order_slot("p1", "SOV", 1)
        state = engine.skip_movement_order("p1", "GER", 1)
        self.assertEqual(state.to_snapshot("p1")["planning_orders"]["GER"], [first, other])
        view = state.to_snapshot("p2")
        self.assertEqual(view["completed_movement_countries"], [])
        self.assertFalse(view["planning_orders"]["GER"])
        self.assertNotIn("GER", view["movement_order_states"])
        self.assertFalse(view["movement_log"])
        self.assertFalse(view["movement_pin_info"])
        state = engine.skip_movement_order("p1", "GER", 0)
        view = state.to_snapshot("observer")
        self.assertEqual(view["completed_movement_countries"], ["GER"])
        self.assertEqual(view["planning_orders"], {"GER": [first, other], "SOV": []})
        self.assertEqual(len(view["movement_log"]), 2)
        state = engine.skip_movement_order("p1", "SOV", 0)
        self.assertEqual(state.to_snapshot("p1")["completed_movement_countries"], ["GER", "SOV"])
        self.assertEqual(state.to_snapshot("p1")["planning_orders"]["SOV"], [duplicate])

    def test_legacy_duplicate_cannot_move_even_if_first_is_skipped_or_invalid(self):
        tiles = {"A": _make_tile("A", ["B"]), "B": _make_tile("B", ["A"])}
        units = {("GER", "01"): Unit("01", "A", UnitType.ARMY, {"inf": 1}, False)}
        orders = {"GER": [{"unit_id": "01", "to_tile_id": tid} for tid in ("A", "B")]}
        for action in ("second_first", "skipped", "invalid", "batch"):
            with self.subTest(action=action):
                engine = _make_engine(tiles, units, {}, ("GER", "SOV"), orders)
                if action == "batch":
                    state = engine.resolve_movement("p1", expected_round=1)
                else:
                    if action == "skipped":
                        engine.skip_movement_order("p1", "GER", 0)
                    elif action == "invalid":
                        engine.execute_movement_order("p1", "GER", 0)
                    state = engine.execute_movement_order("p1", "GER", 1)
                self.assertEqual(state.units["GER", "01"].tile_id, "A")
                self.assertEqual(state.movement_log[-1]["status"], "invalid")
                self.assertEqual(state.movement_log[-1]["order_index"], 1)

    def test_neutral_trade_only_in_global_war(self):
        tiles = {"A": _make_tile("A", ["N"]), "N": replace(_make_tile("N", ["A"]), trade_resource="oil")}
        state = _make_engine(tiles, {}, {}, ("GER", "SOV"), {}, {"GER": ["A"]}).state
        state = replace(state, round_state=replace(state.round_state, phase=Phase.PRODUCTION),
                        countries={**state.countries, "GER": replace(state.countries["GER"], stockpile=Resources(0, 3, 0))})
        for scenario in ("eastern_front", "war_in_the_pacific", "war_in_europe"):
            engine = GameEngine(replace(state, scenario_id=scenario))
            before = engine.state
            self.assertEqual(before.to_snapshot("p1")["available_trades"], {})
            with self.assertRaisesRegex(ValueError, "全球"):
                engine.execute_trade("GER", "N", "iron")
            self.assertIs(engine.state, before)
        engine = GameEngine(replace(state, scenario_id="global_war"))
        self.assertEqual(engine.state.to_snapshot("p1")["available_trades"]["GER"][0]["tile_id"], "N")
        traded = engine.execute_trade("GER", "N", "iron")
        self.assertEqual(traded.countries["GER"].stockpile, Resources(2, 0, 0))
        self.assertFalse(traded.to_snapshot("p1")["available_trades"]["GER"])

    def test_turn_order_and_top_to_bottom_execution(self):
        tiles = {
            "L1": _make_tile("L1", ["L2"]),
            "L2": _make_tile("L2", ["L1", "L3"]),
            "L3": _make_tile("L3", ["L2"]),
        }
        units = {
            ("GER", "01"): Unit("01", "L1", UnitType.ARMY, {"inf": 4}, False),
            ("SOV", "01"): Unit("01", "L3", UnitType.ARMY, {"inf": 2}, False),
        }
        # GER moves first into L2, then SOV moves into L2 (now occupied by GER),
        # and GER's second order from L2 -> L3 is invalid because unit 01 already moved.
        orders = {
            "GER": [
                {"unit_id": "01", "to_tile_id": "L2"},
                {"unit_id": "01", "to_tile_id": "L3"},
            ],
            "SOV": [{"unit_id": "01", "to_tile_id": "L2"}],
        }
        engine = _make_engine(tiles, units, {}, ("GER", "SOV"), orders)
        state = engine.resolve_movement("p1", expected_round=1)
        self.assertEqual(state.round_state.phase, Phase.COMBAT)
        self.assertEqual(state.units[("GER", "01")].tile_id, "L2")
        self.assertEqual(state.units[("SOV", "01")].tile_id, "L2")
        self.assertEqual(state.movement_log[0]["status"], "moved")
        self.assertEqual(state.movement_log[1]["status"], "invalid")
        self.assertEqual(state.movement_log[2]["status"], "moved")
        self.assertTrue(state.tiles["L2"].in_conflict)
        self.assertFalse(state.tiles["L1"].in_conflict)
        self.assertEqual(state.to_snapshot()["conflict_tiles"], ["L2"])

    def test_army_railway_movement_and_blocking(self):
        tiles = {
            "L1": _make_tile("L1", ["L2"]),
            "L2": _make_tile("L2", ["L1", "L3"]),
            "L3": _make_tile("L3", ["L2"]),
        }
        railways = {"L1": ("L2",), "L2": ("L1", "L3"), "L3": ("L2",)}
        units = {
            ("GER", "01"): Unit("01", "L1", UnitType.ARMY, {"inf": 3}, False),
        }
        orders = {"GER": [{"unit_id": "01", "to_tile_id": "L3"}]}

        # 1. Valid 2-step rail move within GER's controlled tiles
        engine = _make_engine(tiles, units, railways, ("GER", "SOV"), orders, {"GER": ["L1", "L2", "L3"]})
        state = engine.resolve_movement("p1", expected_round=1)
        self.assertEqual(state.units[("GER", "01")].tile_id, "L3")

        # 1b. Blocked if destination L3 belongs to another country / is not controlled by GER
        engine_foreign = _make_engine(tiles, units, railways, ("GER", "SOV"), orders, {"GER": ["L1", "L2"], "SOV": ["L3"]})
        state_foreign = engine_foreign.resolve_movement("p1", expected_round=1)
        self.assertEqual(state_foreign.units[("GER", "01")].tile_id, "L1")
        self.assertEqual(state_foreign.movement_log[0]["status"], "invalid")

        # 2. Blocked by railway_usable=False on intermediate tile L2
        engine2 = _make_engine(tiles, units, railways, ("GER", "SOV"), orders, {"GER": ["L1", "L2", "L3"]})
        engine2.set_railway_usable("L2", False)
        state2 = engine2.resolve_movement("p1", expected_round=1)
        self.assertEqual(state2.units[("GER", "01")].tile_id, "L1")
        self.assertEqual(state2.movement_log[0]["status"], "invalid")

        # 3. Blocked by enemy unit on intermediate rail tile L2
        units_with_enemy = {
            ("GER", "01"): Unit("01", "L1", UnitType.ARMY, {"inf": 3}, False),
            ("SOV", "01"): Unit("01", "L2", UnitType.ARMY, {"inf": 1}, False),
        }
        engine3 = _make_engine(tiles, units_with_enemy, railways, ("GER", "SOV"), orders, {"GER": ["L1", "L2", "L3"]})
        state3 = engine3.resolve_movement("p1", expected_round=1)
        self.assertEqual(state3.units[("GER", "01")].tile_id, "L1")
        self.assertEqual(state3.movement_log[0]["status"], "invalid")

    def test_army_land_pinning_splits_and_balances_existing_troops(self):
        tiles = {
            "L1": _make_tile("L1", ["L2"]),
            "L2": _make_tile("L2", ["L1"]),
        }
        # Enemy has 4 troops on L1; friendly has unit 01 (5 troops) + unit 02 (2 troops).
        # Leaving L1 must keep >= 4 friendly troops: unit 02 has 2, so unit 01 must leave 2 and can move 3.
        units = {
            ("GER", "01"): Unit("01", "L1", UnitType.ARMY, {"inf": 3, "arm": 2}, False),
            ("GER", "02"): Unit("02", "L1", UnitType.ARMY, {"inf": 2}, False),
            ("SOV", "01"): Unit("01", "L1", UnitType.ARMY, {"inf": 4}, False),
        }
        orders = {"GER": [{"unit_id": "01", "to_tile_id": "L2"}]}
        engine = _make_engine(tiles, units, {}, ("GER", "SOV"), orders)
        state = engine.resolve_movement("p1", expected_round=1)

        self.assertEqual(state.units[("GER", "01")].tile_id, "L2")
        self.assertEqual(sum(state.units[("GER", "01")].strength.values()), 3)
        self.assertIn(("GER", "03"), state.units)
        self.assertEqual(state.units[("GER", "03")].tile_id, "L1")
        self.assertEqual(sum(state.units[("GER", "03")].strength.values()), 2)

    def test_army_land_to_sea_2_steps_and_sea_to_land_1_step(self):
        tiles = {
            "L1": _make_tile("L1", ["S1"]),
            "S1": _make_tile("S1", ["L1", "S2"], is_sea=True),
            "S2": _make_tile("S2", ["S1", "L2"], is_sea=True),
            "L2": _make_tile("L2", ["S2"]),
        }
        # Land -> Sea (2 steps): unmatched enemy navy at S1 pins the entire transport at S1
        units = {
            ("GER", "01"): Unit("01", "L1", UnitType.ARMY, {"inf": 5}, False),
            ("SOV", "01"): Unit("01", "S1", UnitType.NAVY, {"CR": 2}, False),
        }
        orders = {"GER": [{"unit_id": "01", "to_tile_id": "S2"}]}
        engine = _make_engine(tiles, units, {}, ("GER", "SOV"), orders)
        state = engine.resolve_movement("p1", expected_round=1)
        self.assertEqual(state.units[("GER", "01")].tile_id, "S1")
        self.assertEqual(state.units[("GER", "01")].strength, {"inf": 5})
        self.assertEqual(state.movement_log[0]["status"], "pinned_stopped")
        self.assertTrue(state.units[("GER", "01")].used)
        self.assertNotIn(("GER", "02"), state.units)

        # Sea -> Land: 2 steps (S1 -> S2 -> L2) is invalid; 1 step (S2 -> L2) is valid
        units2 = {("GER", "01"): Unit("01", "S1", UnitType.ARMY, {"inf": 3}, False)}
        engine2 = _make_engine(tiles, units2, {}, ("GER", "SOV"), {"GER": [{"unit_id": "01", "to_tile_id": "L2"}]})
        state2 = engine2.resolve_movement("p1", expected_round=1)
        self.assertEqual(state2.units[("GER", "01")].tile_id, "S1")
        self.assertEqual(state2.movement_log[0]["status"], "invalid")

        units3 = {("GER", "01"): Unit("01", "S2", UnitType.ARMY, {"inf": 3}, False)}
        engine3 = _make_engine(tiles, units3, {}, ("GER", "SOV"), {"GER": [{"unit_id": "01", "to_tile_id": "L2"}]})
        state3 = engine3.resolve_movement("p1", expected_round=1)
        self.assertEqual(state3.units[("GER", "01")].tile_id, "L2")

    def test_navy_2_steps_with_pinning_and_air_force_unpinned(self):
        tiles = {
            "S1": _make_tile("S1", ["S2", "L1"], is_sea=True),
            "S2": _make_tile("S2", ["S1", "S3"], is_sea=True),
            "S3": _make_tile("S3", ["S2"], is_sea=True),
            "L1": _make_tile("L1", ["S1"]),
        }
        units = {
            ("GER", "01"): Unit("01", "S1", UnitType.NAVY, {"BB": 2, "SS": 2}, False),
            ("GER", "02"): Unit("02", "S1", UnitType.AIR_FORCE, {"ftr": 3}, False),
            ("SOV", "01"): Unit("01", "S2", UnitType.NAVY, {"CR": 2}, False),
            ("SOV", "02"): Unit("02", "S1", UnitType.NAVY, {"SS": 1}, False),
        }
        # Navy 01 leaves 1 at S1 (pinned by SOV 02), then at S2 leaves 2 (pinned by SOV 01), 1 reaches S3
        # Air Force 02 flies 2 steps S1 -> S2 -> S3 without being pinned
        orders = {
            "GER": [
                {"unit_id": "01", "to_tile_id": "S3"},
                {"unit_id": "02", "to_tile_id": "S3"},
            ]
        }
        engine = _make_engine(tiles, units, {}, ("GER", "SOV"), orders)
        state = engine.resolve_movement("p1", expected_round=1)

        self.assertEqual(state.units[("GER", "01")].tile_id, "S3")
        self.assertEqual(sum(state.units[("GER", "01")].strength.values()), 1)
        self.assertEqual(state.units[("GER", "03")].tile_id, "S1")
        self.assertEqual(sum(state.units[("GER", "03")].strength.values()), 1)
        self.assertEqual(state.units[("GER", "04")].tile_id, "S2")
        self.assertEqual(sum(state.units[("GER", "04")].strength.values()), 2)

        self.assertEqual(state.units[("GER", "02")].tile_id, "S3")
        self.assertEqual(state.units[("GER", "02")].strength, {"ftr": 3})

    def test_interactive_execute_and_skip_orders_across_turn_order(self):
        tiles = {
            "L1": _make_tile("L1", ["L2"]),
            "L2": _make_tile("L2", ["L1", "L3"]),
            "L3": _make_tile("L3", ["L2"]),
        }
        units = {
            ("GER", "01"): Unit("01", "L1", UnitType.ARMY, {"inf": 2}, False),
            ("GER", "02"): Unit("02", "L1", UnitType.ARMY, {"inf": 2}, False),
            ("SOV", "01"): Unit("01", "L3", UnitType.ARMY, {"inf": 2}, False),
        }
        orders = {
            "GER": [
                {"unit_id": "01", "to_tile_id": "L2"},
                {"unit_id": "02", "to_tile_id": "L3"},  # invalid: 2 steps without rail
            ],
            "SOV": [
                {"unit_id": "01", "to_tile_id": "L2"},  # will be skipped
            ],
        }
        engine = _make_engine(tiles, units, {}, ("GER", "SOV"), orders)
        engine._state = engine._state.__class__(
            **{
                **engine._state.__dict__,
                "movement_order_states": {"GER": ("pending", "pending"), "SOV": ("pending",)},
                "movement_turn_index": 0,
            }
        )

        # 1. Execute GER order 0 -> valid, moves 01 to L2
        s1 = engine.execute_movement_order("p1", "GER", 0)
        self.assertEqual(s1.units[("GER", "01")].tile_id, "L2")
        self.assertEqual(s1.movement_order_states["GER"], ("moved", "pending"))
        self.assertEqual(s1.to_snapshot()["active_movement_country"], "GER")

        # 2. Execute GER order 1 -> invalid, crossed out, turn advances to SOV
        s2 = engine.execute_movement_order("p1", "GER", 1)
        self.assertEqual(s2.units[("GER", "02")].tile_id, "L1")
        self.assertEqual(s2.movement_order_states["GER"], ("moved", "invalid"))
        self.assertEqual(s2.to_snapshot()["active_movement_country"], "SOV")

        # 3. Skip SOV order 0 -> skipped, phase advances to COMBAT
        s3 = engine.skip_movement_order("p1", "SOV", 0)
        self.assertEqual(s3.units[("SOV", "01")].tile_id, "L3")
        self.assertEqual(s3.movement_order_states["SOV"], ("skipped",))
        self.assertEqual(s3.round_state.phase, Phase.COMBAT)

    def test_fully_pinned_unit_marks_order_invalid(self):
        tiles = {
            "L1": _make_tile("L1", ["L2"]),
            "L2": _make_tile("L2", ["L1"]),
        }
        units = {
            ("GER", "01"): Unit("01", "L1", UnitType.ARMY, {"inf": 2}, False),
            ("SOV", "01"): Unit("01", "L1", UnitType.ARMY, {"inf": 3}, False),
        }
        engine = _make_engine(tiles, units, {}, ("GER", "SOV"), {"GER": [{"unit_id": "01", "to_tile_id": "L2"}]})
        engine._state = engine._state.__class__(
            **{
                **engine._state.__dict__,
                "movement_order_states": {"GER": ("pending",), "SOV": ()},
                "movement_turn_index": 0,
            }
        )
        state = engine.execute_movement_order("p1", "GER", 0)
        self.assertEqual(state.units[("GER", "01")].tile_id, "L1")
        self.assertEqual(state.movement_order_states["GER"], ("invalid",))
        self.assertEqual(state.round_state.phase, Phase.COMBAT)

    def test_carrier_aircraft_phase_before_conflict_markers(self):
        tiles = {
            "S1": _make_tile("S1", ["L1"], is_sea=True),
            "L1": _make_tile("L1", ["S1"]),
        }
        units = {
            ("GER", "01"): Unit("01", "S1", UnitType.NAVY, {"CR": 1, "CV": 2}, False),
            ("SOV", "01"): Unit("01", "L1", UnitType.ARMY, {"inf": 2}, False),
        }
        engine = _make_engine(tiles, units, {}, ("GER", "SOV"), {})
        engine._state = engine._state.__class__(
            **{
                **engine._state.__dict__,
                "round_state": RoundState(OfficerAssignments("p1"), round_number=1, phase=Phase.MOVEMENT),
            }
        )
        # Resolving movement with CV present enters CARRIER_AIRCRAFT before placing conflict markers
        s1 = engine.resolve_movement("p1", expected_round=1)
        self.assertEqual(s1.round_state.phase, Phase.CARRIER_AIRCRAFT)
        self.assertEqual(s1.carrier_pending_fleets, (("GER", "01"),))
        self.assertEqual(s1.phase_confirmations, ("SOV",))
        self.assertFalse(s1.tiles["L1"].in_conflict)

        # The final dispatch stays reversible until confirmation.
        sent = engine.dispatch_carrier_aircraft("p1", "GER", "01", "L1")
        self.assertEqual(sent.round_state.phase, Phase.CARRIER_AIRCRAFT)
        self.assertEqual(sent.phase_confirmations, ("SOV",))
        self.assertFalse(sent.tiles["L1"].in_conflict)
        undone = engine.undo_air_action("GER", "02")
        self.assertEqual(undone.units, s1.units)
        self.assertEqual(undone.countries, s1.countries)
        self.assertEqual(undone.carrier_pending_fleets, s1.carrier_pending_fleets)
        engine.dispatch_carrier_aircraft("p1", "GER", "01", "L1")
        s2 = engine.finish_carrier_phase("p1", "GER")
        with self.assertRaises(ValueError):
            engine.undo_air_action("GER", "02")
        self.assertEqual(s2.round_state.phase, Phase.COMBAT)
        self.assertEqual(s2.carrier_pending_fleets, ())
        self.assertEqual(s2.phase_confirmations, ())
        self.assertIn(("GER", "02"), s2.units)
        ca = s2.units[("GER", "02")]
        self.assertEqual(ca.tile_id, "L1")
        self.assertEqual(ca.unit_type, UnitType.AIR_FORCE)
        self.assertEqual(ca.strength, {"ftr": 2})
        self.assertTrue(ca.is_carrier_air)
        self.assertTrue(s2.tiles["L1"].in_conflict)

    def test_air_force_flies_over_impassable_but_cannot_land_or_dispatch_there(self) -> None:
        tiles = {
            "A": _make_tile("A", ["IMP"]),
            "IMP": _make_tile("IMP", ["A", "B", "S1"], is_impassable=True),
            "B": _make_tile("B", ["IMP"]),
            "S1": _make_tile("S1", ["IMP"], is_sea=True),
        }
        units = {
            ("GER", "01"): Unit("01", "A", UnitType.AIR_FORCE, {"ftr": 2}, False),
            ("GER", "02"): Unit("02", "A", UnitType.AIR_FORCE, {"bmr": 1}, False),
            ("GER", "03"): Unit("03", "S1", UnitType.NAVY, {"CV": 1}, False),
        }
        engine = _make_engine(
            tiles,
            units,
            {},
            ("GER",),
            {
                "GER": [
                    {"unit_id": "01", "to_tile_id": "B"},
                    {"unit_id": "02", "to_tile_id": "IMP"},
                ]
            },
            tile_owners={"GER": ["A", "B"]},
        )
        s = engine.resolve_movement("p1", expected_round=1)
        # 01 flies over IMP (2 steps) to B; 02 trying to end on IMP is rejected.
        self.assertEqual(s.units[("GER", "01")].tile_id, "B")
        self.assertEqual(s.units[("GER", "02")].tile_id, "A")
        self.assertEqual(s.movement_log[0]["status"], "moved")
        self.assertEqual(s.movement_log[0]["path"], ["A", "IMP", "B"])
        self.assertEqual(s.movement_log[1]["status"], "invalid")

        # Carrier aircraft cannot dispatch onto an impassable tile.
        self.assertEqual(s.round_state.phase, Phase.CARRIER_AIRCRAFT)
        with self.assertRaises(ValueError):
            engine.dispatch_carrier_aircraft("p1", "GER", "03", "IMP")

        # Air landing can fly over IMP to reach B, but cannot land on IMP itself.
        landing = valid_air_landing_tiles(s.units[("GER", "02")], "GER", s.countries, s.tiles, s.units)
        self.assertIn("A", landing)
        self.assertIn("B", landing)
        self.assertNotIn("IMP", landing)

    def test_sea_pin_counts_ships_only_and_allows_direct_allied_landing(self):
        tiles = {
            "S": _make_tile("S", ["T", "L", "N"], is_sea=True),
            "T": _make_tile("T", ["S"], is_sea=True),
            "L": replace(_make_tile("L", ["S"]), in_conflict=True),
            "N": _make_tile("N", ["S"]),
        }
        for enemy_ships, target, expected in [
            (3, "T", "S"), (2, "T", "T"), (1, "T", "T"),
            (3, "L", "L"), (3, "N", "S"),
        ]:
            with self.subTest(enemy_ships=enemy_ships, target=target):
                units = {
                    ("GER", "01"): Unit("01", "S", UnitType.ARMY, {"inf": 3, "art": 2}, False),
                    ("ITA", "01"): Unit("01", "S", UnitType.NAVY, {"SS": 1, "BB": 1}, False),
                    ("SOV", "01"): Unit("01", "S", UnitType.NAVY, {"CR": enemy_ships}, False),
                    ("SOV", "02"): Unit("02", "L", UnitType.ARMY, {"inf": 1}, False),
                }
                # Only the side that would change the expected outcome gets extra non-ships.
                extra = "GER" if enemy_ships > 2 else "SOV"
                units[extra, "03"] = Unit("03", "S", UnitType.AIR_FORCE, {"ftr": 5}, False)
                units[extra, "04"] = Unit("04", "S", UnitType.ARMY, {"arm": 6}, False)
                orders = {"GER": [{"unit_id": "01", "to_tile_id": target}]}
                engine = _make_engine(tiles, units, {}, ("GER", "ITA", "SOV"), orders, {"ITA": ["L"]})
                self.assertFalse(engine.state.to_snapshot()["movement_pin_info"])
                result = engine.execute_movement_order("p1", "GER", 0)
                self.assertEqual(result.units["GER", "01"].tile_id, expected)
                self.assertEqual(result.units["GER", "01"].strength, {"inf": 3, "art": 2})
                self.assertFalse(result.movement_log[0]["splits"])

    def test_sea_pinning_transports_and_navies_follow_rulebook(self) -> None:
        tiles = {
            "S1": _make_tile("S1", ["S2", "L_FRIEND", "L_ENEMY"], is_sea=True),
            "S2": _make_tile("S2", ["S1"], is_sea=True),
            "L_FRIEND": _make_tile("L_FRIEND", ["S1"]),
            "L_ENEMY": _make_tile("L_ENEMY", ["S1"]),
        }

        # 1. Enemy navy > friendly navy (1 > 0): entire transport (3 inf) is pinned,
        #    and another friendly transport (5 inf) does NOT offset pinning.
        units1 = {
            ("GER", "01"): Unit("01", "S1", UnitType.ARMY, {"inf": 3}, False),
            ("GER", "02"): Unit("02", "S1", UnitType.ARMY, {"inf": 5}, False),
            ("SOV", "01"): Unit("01", "S1", UnitType.NAVY, {"SS": 1}, False),
        }
        eng1 = _make_engine(
            tiles, units1, {}, ("GER", "SOV"),
            {"GER": [{"unit_id": "01", "to_tile_id": "S2"}]},
            tile_owners={"GER": ["L_FRIEND"], "SOV": ["L_ENEMY"]},
        )
        s1 = eng1.resolve_movement("p1", expected_round=1)
        self.assertEqual(s1.units[("GER", "01")].tile_id, "S1")
        self.assertEqual(s1.units[("GER", "01")].strength, {"inf": 3})
        self.assertEqual(s1.movement_log[0]["status"], "pinned_stopped")

        # 2. Exception: landing on adjacent friendly-controlled land ignores sea pinning.
        eng2 = _make_engine(
            tiles, dict(units1), {}, ("GER", "SOV"),
            {"GER": [{"unit_id": "01", "to_tile_id": "L_FRIEND"}]},
            tile_owners={"GER": ["L_FRIEND"], "SOV": ["L_ENEMY"]},
        )
        s2 = eng2.resolve_movement("p1", expected_round=1)
        self.assertEqual(s2.units[("GER", "01")].tile_id, "L_FRIEND")
        self.assertEqual(s2.movement_log[0]["status"], "moved")

        # 3. Landing on adjacent enemy-controlled land is still pinned.
        eng3 = _make_engine(
            tiles, dict(units1), {}, ("GER", "SOV"),
            {"GER": [{"unit_id": "01", "to_tile_id": "L_ENEMY"}]},
            tile_owners={"GER": ["L_FRIEND"], "SOV": ["L_ENEMY"]},
        )
        s3 = eng3.resolve_movement("p1", expected_round=1)
        self.assertEqual(s3.units[("GER", "01")].tile_id, "S1")
        self.assertEqual(s3.movement_log[0]["status"], "pinned_stopped")

        # 4. Friendly navy >= enemy navy (1 >= 1): transport is NOT pinned.
        units4 = {
            ("GER", "01"): Unit("01", "S1", UnitType.ARMY, {"inf": 3}, False),
            ("GER", "02"): Unit("02", "S1", UnitType.NAVY, {"CR": 1}, False),
            ("SOV", "01"): Unit("01", "S1", UnitType.NAVY, {"SS": 1}, False),
        }
        eng4 = _make_engine(
            tiles, units4, {}, ("GER", "SOV"),
            {"GER": [{"unit_id": "01", "to_tile_id": "S2"}]},
            tile_owners={"GER": ["L_FRIEND"], "SOV": ["L_ENEMY"]},
        )
        s4 = eng4.resolve_movement("p1", expected_round=1)
        self.assertEqual(s4.units[("GER", "01")].tile_id, "S2")
        self.assertEqual(s4.movement_log[0]["status"], "moved")

        # Aircraft and embarked armies neither pin ships nor offset enemy ships.
        units5 = {
            ("GER", "01"): Unit("01", "S1", UnitType.NAVY, {"CR": 2}, False),
            ("SOV", "01"): Unit("01", "S1", UnitType.ARMY, {"inf": 5}, False),
            ("SOV", "02"): Unit("02", "S1", UnitType.AIR_FORCE, {"ftr": 5}, False),
        }
        eng5 = _make_engine(
            tiles, units5, {}, ("GER", "SOV"),
            {"GER": [{"unit_id": "01", "to_tile_id": "S2"}]},
        )
        s5 = eng5.resolve_movement("p1", expected_round=1)
        self.assertEqual(s5.units[("GER", "01")].tile_id, "S2")
        self.assertEqual(s5.movement_log[0]["status"], "moved")

        units6 = {
            ("GER", "01"): Unit("01", "S1", UnitType.NAVY, {"CR": 2}, False),
            ("GER", "02"): Unit("02", "S1", UnitType.ARMY, {"inf": 5}, False),
            ("GER", "03"): Unit("03", "S1", UnitType.AIR_FORCE, {"ftr": 5}, False),
            ("SOV", "01"): Unit("01", "S1", UnitType.NAVY, {"CR": 2}, False),
        }
        eng6 = _make_engine(
            tiles, units6, {}, ("GER", "SOV"),
            {"GER": [{"unit_id": "01", "to_tile_id": "S2"}]},
        )
        s6 = eng6.resolve_movement("p1", expected_round=1)
        self.assertEqual(s6.units[("GER", "01")].tile_id, "S1")
        self.assertEqual(s6.movement_log[0]["status"], "pinned_stopped")

    def test_air_and_navy_same_tile_movement_and_navy_route_selection(self) -> None:
        from server.warroom_server.game.movement import PinChoiceRequired, RouteChoiceRequired
        from server.warroom_server.transport import ClientSession, RoomManager

        tiles = {
            "L1": _make_tile("L1", ["A"]),
            "A": _make_tile("A", ["B", "C", "L1"], is_sea=True),
            "B": _make_tile("B", ["A"], is_sea=True),
            "C": _make_tile("C", ["A"], is_sea=True),
            "ISOLATED_SEA": _make_tile("ISOLATED_SEA", ["L1"], is_sea=True),
        }

        # 1. Air force same-tile move succeeds directly without route choice or pinning; army fails.
        units_air = {
            ("GER", "01"): Unit("01", "L1", UnitType.AIR_FORCE, {"ftr": 2}, False),
            ("GER", "02"): Unit("02", "L1", UnitType.ARMY, {"inf": 2}, False),
            ("SOV", "01"): Unit("01", "L1", UnitType.ARMY, {"inf": 5}, False),
        }
        eng_air = _make_engine(
            tiles,
            units_air,
            {},
            ("GER", "SOV"),
            {
                "GER": [
                    {"unit_id": "01", "to_tile_id": "L1"},
                    {"unit_id": "02", "to_tile_id": "L1"},
                ]
            },
            tile_owners={"GER": ["L1"]},
        )
        s_air1 = eng_air.execute_movement_order("p1", "GER", 0)
        self.assertTrue(s_air1.units[("GER", "01")].used)
        self.assertEqual(s_air1.units[("GER", "01")].tile_id, "L1")
        self.assertEqual(s_air1.movement_order_states["GER"][0], "moved")
        s_air2 = eng_air.execute_movement_order("p1", "GER", 1)
        self.assertFalse(s_air2.units[("GER", "02")].used)
        self.assertEqual(s_air2.movement_order_states["GER"][1], "invalid")

        # 2. Navy same-tile move requires interactive route choice (A-B-A vs A-C-A), and respects pinning on chosen mid tile.
        units_navy = {
            ("GER", "01"): Unit("01", "A", UnitType.NAVY, {"CR": 2, "SS": 1}, False),
            ("SOV", "01"): Unit("01", "C", UnitType.NAVY, {"CR": 1}, False),
        }
        eng_navy = _make_engine(
            tiles,
            units_navy,
            {},
            ("GER", "SOV"),
            {"GER": [{"unit_id": "01", "to_tile_id": "A"}]},
        )
        # No path supplied -> RouteChoiceRequired listing A-B-A (0 enemy) and A-C-A (1 enemy).
        with self.assertRaises(RouteChoiceRequired) as rc_ctx:
            eng_navy.execute_movement_order("p1", "GER", 0)
        info = rc_ctx.exception.info
        self.assertEqual(info["paths"], [["A", "B", "A"], ["A", "C", "A"]])
        opts_by_mid = {o["mid_tile_id"]: o["enemy_ships"] for o in info["options"]}
        self.assertEqual(opts_by_mid, {"B": 0, "C": 1})

        # Picking A -> C -> A hits 1 enemy ship on C -> raises PinChoiceRequired on C preserving path!
        with self.assertRaises(PinChoiceRequired) as pin_ctx:
            eng_navy.execute_movement_order("p1", "GER", 0, path=["A", "C", "A"])
        self.assertEqual(pin_ctx.exception.info["tile_id"], "C")
        self.assertEqual(pin_ctx.exception.info["must_leave"], 1)
        self.assertEqual(pin_ctx.exception.info["path"], ["A", "C", "A"])

        # Replaying with chosen path and leave_by_tile leaves 1 SS on C and returns 2 CR to A.
        after_c = eng_navy.execute_movement_order(
            "p1", "GER", 0, leave_by_tile={"C": {"SS": 1}}, path=["A", "C", "A"]
        )
        self.assertEqual(after_c.units[("GER", "01")].tile_id, "A")
        self.assertEqual(after_c.units[("GER", "01")].strength, {"CR": 2})
        self.assertTrue(after_c.units[("GER", "01")].used)
        left_on_c = [u for (cid, _), u in after_c.units.items() if cid == "GER" and u.tile_id == "C"]
        self.assertEqual(len(left_on_c), 1)
        self.assertEqual(left_on_c[0].strength, {"SS": 1})

        # 3. Picking clean A -> B -> A via ClientSession transport returns movement_route_choice then moves cleanly.
        eng_b = _make_engine(
            tiles,
            units_navy,
            {},
            ("GER", "SOV"),
            {"GER": [{"unit_id": "01", "to_tile_id": "A"}]},
        )
        sess = ClientSession(player_id="p1", room_manager=RoomManager())
        sess.engine = eng_b
        r1 = sess.handle_message({"type": "execute_movement_order", "country_id": "GER", "order_index": 0})
        self.assertEqual(r1["type"], "movement_route_choice")
        self.assertEqual(r1["paths"], [["A", "B", "A"], ["A", "C", "A"]])
        r2 = sess.handle_message({
            "type": "execute_movement_order",
            "country_id": "GER",
            "order_index": 0,
            "path": ["A", "B", "A"],
            "version": r1["version"],
        })
        self.assertEqual(r2["type"], "state_snapshot")
        self.assertEqual(eng_b.state.units[("GER", "01")].tile_id, "A")
        self.assertEqual(eng_b.state.units[("GER", "01")].strength, {"CR": 2, "SS": 1})
        self.assertTrue(eng_b.state.units[("GER", "01")].used)

        # 4. Navy in isolated sea tile (no adjacent sea tile) cannot round-trip -> invalid.
        units_iso = {("GER", "01"): Unit("01", "ISOLATED_SEA", UnitType.NAVY, {"CR": 1}, False)}
        eng_iso = _make_engine(
            tiles,
            units_iso,
            {},
            ("GER",),
            {"GER": [{"unit_id": "01", "to_tile_id": "ISOLATED_SEA"}]},
        )
        s_iso = eng_iso.execute_movement_order("p1", "GER", 0)
        self.assertEqual(s_iso.movement_order_states["GER"][0], "invalid")
        self.assertFalse(s_iso.units[("GER", "01")].used)


if __name__ == "__main__":
    unittest.main()
