import asyncio
import struct
import unittest
from dataclasses import replace
from unittest.mock import patch

from server.warroom_server.game.combat_session import (
    open_combat_session,
    roll_or_advance_combat,
)
from server.warroom_server.game.economy import settle_economy
from server.warroom_server.game.engine import GameEngine
from server.warroom_server.game.models import CountryStatus, Resources, Unit, UnitType
from server.warroom_server.game.morale import (
    apply_status_penalties,
    check_collapsed_nations,
)
from server.warroom_server.game.movement import (
    find_usable_railway_path,
    update_conflict_markers,
)
from server.warroom_server.game.phases import OfficerAssignments, Phase, RoundState
from server.warroom_server.scenarios import _PROJECT_ROOT
from server.warroom_server.transport import ClientSession, RoomManager, read_ws_frame


class AuditFixesTests(unittest.TestCase):
    def test_intermediate_pin_waits_for_choice_without_committing_earlier_splits(self):
        session = ClientSession(player_id="p", room_manager=RoomManager())
        session.handle_message({"type": "start_solo", "scenario_id": "global_war", "country_id": "GER"})
        initial = session.engine.state
        for pin_at_start in (False, True):
            units = {
                ("GER", "910"): Unit("910", "P-1", UnitType.NAVY, {"CR": 2, "BB": 1}, False),
                ("USA", "911"): Unit("911", "P-2", UnitType.NAVY, {"CR": 1}, False),
            }
            if pin_at_start:
                units["USA", "912"] = Unit("912", "P-1", UnitType.NAVY, {"CR": 1}, False)
            state = replace(
                initial, units=units, round_state=replace(initial.round_state, phase=Phase.MOVEMENT),
                turn_order=tuple(initial.countries),
                planning_orders={"GER": [{"unit_id": "910", "to_tile_id": "P-3"}]},
                movement_order_states={"GER": ("pending",)},
            )
            session.engine = GameEngine(state)
            cmd = {"type": "execute_movement_order", "country_id": "GER", "order_index": 0}
            if pin_at_start:
                cmd["leave_strength"] = {"CR": 1}
            prompt = session.handle_message(cmd)
            self.assertEqual(prompt["type"], "movement_pin_choice")
            self.assertEqual(prompt["tile_id"], "P-2")
            self.assertEqual(prompt["must_leave"], 1)
            self.assertEqual(prompt["strength"], {"CR": 2 - int(pin_at_start), "BB": 1})
            self.assertIs(session.engine.state, state)
            cmd.pop("leave_strength", None)
            cmd.update(version=prompt["version"], leave_by_tile=prompt["previous_choices"])
            cmd["leave_by_tile"]["P-2"] = {"BB": 2}
            with self.assertRaises(ValueError):
                session.handle_message(cmd)
            cmd["leave_by_tile"]["P-2"] = {"BB": 1}
            with self.assertRaises(ValueError):
                session.handle_message({**cmd, "version": state.version - 1})
            self.assertIs(session.engine.state, state)
            self.assertEqual(session.handle_message(cmd)["type"], "state_snapshot")
            after = session.engine.state
            self.assertEqual(after.units["GER", "910"].tile_id, "P-3")
            self.assertEqual(after.units["GER", "910"].strength, {"CR": 2 - int(pin_at_start)})
            self.assertEqual(len(after.movement_log), 1)
            self.assertEqual(after.movement_log[0]["splits"][-1]["left_strength"], {"BB": 1})

    def test_planning_oil_bid_validation_and_deduction(self):
        engine = GameEngine.from_scenario({"GER": "p1", "SOV": "p2"}, OfficerAssignments("p1"))
        engine.settle_economy("p1", expected_round=1)
        # GER starts with 4 oil; bidding 5 oil must fail.
        with self.assertRaises(ValueError):
            engine.submit_planning("GER", 5, [])

        engine.submit_planning("GER", 3, [])
        engine.submit_planning("SOV", 2, [])
        engine.pick_turn_order_slot("p1", "GER", 0)
        state = engine.pick_turn_order_slot("p1", "SOV", 1)
        self.assertEqual(state.turn_order, ("GER", "SOV"))
        # Bids must be deducted upon finishing turn order.
        self.assertEqual(state.countries["GER"].stockpile.oil, 1)
        self.assertEqual(state.countries["SOV"].stockpile.oil, 4)

    def test_china_cannot_bid_oil(self):
        global_path = _PROJECT_ROOT / "warroom/data/global_war.json"
        players = {cid: f"p_{cid}" for cid in ("GER", "ITA", "JPN", "SOV", "UK", "USA", "CHN")}
        engine = GameEngine.from_scenario(
            players, OfficerAssignments("p_GER"), scenario_path=global_path
        )
        engine.settle_economy("p_GER", expected_round=1)
        with self.assertRaises(ValueError):
            engine.submit_planning("CHN", 1, [])

    def test_eastern_front_pressure_limits_nonzero_and_once_per_round_medal_rollback(self):
        engine = GameEngine.from_scenario({"GER": "p1", "SOV": "p2"}, OfficerAssignments("p1"))
        self.assertGreater(engine.state.countries["GER"].pressure_limit, 0)
        self.assertGreater(engine.state.countries["SOV"].pressure_limit, 0)

        # Put GER in MORALE phase with status > START and 12 medals (GER limit is 6)
        rs = RoundState(round_number=1, phase=Phase.MORALE, officers=OfficerAssignments("p1"))
        ger = replace(
            engine.state.countries["GER"],
            status=CountryStatus.LABOR_AND_CIVIL_UNREST,
            medals=12,
        )
        engine._state = replace(
            engine.state,
            round_state=rs,
            countries={**engine.state.countries, "GER": ger},
        )
        # First rollback succeeds (6 medals -> START, leaving 6)
        s1 = engine.spend_medals_reduce_status("GER")
        self.assertEqual(s1.countries["GER"].status, CountryStatus.START)
        self.assertEqual(s1.countries["GER"].medals, 6)
        self.assertEqual(s1.to_snapshot()["morale_status_reduced_countries"], ["GER"])

        # Manually put GER in unrest again and verify a second rollback in the same round is rejected.
        engine._state = replace(
            engine._state,
            countries={
                **engine._state.countries,
                "GER": replace(engine._state.countries["GER"], status=CountryStatus.LABOR_AND_CIVIL_UNREST),
            },
        )
        with self.assertRaises(ValueError):
            engine.spend_medals_reduce_status("GER")

    def test_morale_zones_cumulative_penalties_and_only_gray_with_zero_units_collapses(self):
        engine = GameEngine.from_scenario({"GER": "p1", "SOV": "p2"}, OfficerAssignments("p1"))
        rs = RoundState(round_number=1, phase=Phase.MORALE, officers=OfficerAssignments("p1"))

        ger_red = replace(
            engine.state.countries["GER"],
            status=CountryStatus.ECONOMIC_COLLAPSE,
            stockpile=Resources(oil=5, iron=5, osr=5),
        )
        sov_gray = replace(
            engine.state.countries["SOV"],
            status=CountryStatus.MASS_DESERTIONS,
            stress=3,
            stockpile=Resources(oil=5, iron=5, osr=5),
        )
        countries = {"GER": ger_red, "SOV": sov_gray}

        next_c, next_t, discards, desertions = apply_status_penalties(
            countries, engine.state.tiles, engine.state.units
        )
        # Red zone must NOT pre-mark is_collapsed=True; cumulative resource discard must apply.
        self.assertFalse(next_c["GER"].is_collapsed)
        self.assertGreater(discards.get("GER", 0), 0)
        # Gray zone must receive BOTH resource discard AND desertions (not mutually exclusive).
        self.assertGreater(discards.get("SOV", 0), 0)
        self.assertEqual(desertions.get("SOV", 0), 3)

        # Red zone still receives 0 income during ECONOMY without being is_collapsed.
        econ_rs = RoundState(round_number=2, phase=Phase.ECONOMY, officers=OfficerAssignments("p1"))
        econ_res = settle_economy(
            econ_rs,
            next_c,
            next_t,
            "p1",
            expected_round=2,
        )
        self.assertEqual(econ_res.countries["GER"].stockpile, Resources(5, 5, 5))

        # Only MASS_DESERTIONS + 0 units collapses; ECONOMIC_COLLAPSE + 0 units does not.
        collapsed = check_collapsed_nations(next_c, next_t, units={})
        self.assertFalse(collapsed["GER"].is_collapsed)
        self.assertTrue(collapsed["SOV"].is_collapsed)

    def test_railway_enemy_territory_nap_and_start_pinning(self):
        global_path = _PROJECT_ROOT / "warroom/data/global_war.json"
        players = {cid: f"p_{cid}" for cid in ("GER", "ITA", "JPN", "SOV", "UK", "USA", "CHN")}
        engine = GameEngine.from_scenario(
            players, OfficerAssignments("p_GER"), scenario_path=global_path
        )
        state = engine.state
        # Find two railway-connected tiles where one is SOV and adjacent railway tile is owned by GER/JPN.
        # Verify SOV cannot use GER-owned rail tile G4 (or transfer a rail neighbor of R1 to GER).
        r1_rail_neighbors = state.railways.get("R1", ())
        self.assertTrue(len(r1_rail_neighbors) > 0)
        mid_tid = r1_rail_neighbors[0]
        further = [n for n in state.railways.get(mid_tid, ()) if n != "R1"]
        self.assertTrue(len(further) > 0)
        goal_tid = further[0]

        # Give mid_tid to JPN while pact_active=True -> SOV still cannot rail through non-friendly JPN tile!
        jpn = state.countries["JPN"]
        sov = state.countries["SOV"]
        mod_countries = {
            **state.countries,
            "SOV": replace(sov, tile_ids=[t for t in sov.tile_ids if t != mid_tid]),
            "JPN": replace(jpn, tile_ids=[*jpn.tile_ids, mid_tid]),
        }
        path = find_usable_railway_path(
            "R1", goal_tid, "SOV", mod_countries, state.tiles, state.units, state.railways, pact_active=True
        )
        self.assertIsNone(path)

        # Now test start-tile pinning on railway movement: if enemy army pins entire SOV army on R1, rail order must fail!
        engine_ef = GameEngine.from_scenario({"GER": "p1", "SOV": "p2"}, OfficerAssignments("p1"))
        engine_ef.settle_economy("p1", expected_round=1)
        # Find a friendly SOV railway path starting at R1
        ef_state = engine_ef.state
        sov_tiles = set(ef_state.countries["SOV"].tile_ids)
        sov_unit = next(
            u for (cid, _), u in ef_state.units.items()
            if cid == "SOV" and u.unit_type == UnitType.ARMY and ef_state.railways.get(u.tile_id)
        )
        start_tid = sov_unit.tile_id
        rail_dest = next(
            n for n in ef_state.railways[start_tid] if n in sov_tiles
        )
        # Place huge GER army on start_tid so SOV army is 100% pinned
        total_sov = sum(sov_unit.strength.values())
        pin_ger_unit = Unit(id="99", tile_id=start_tid, unit_type=UnitType.ARMY, strength={"inf": total_sov + 5}, used=False)
        engine_ef._state = replace(
            engine_ef._state,
            units={**ef_state.units, ("GER", "99"): pin_ger_unit},
        )
        engine_ef.submit_planning(
            "SOV", 0, [{"unit_id": sov_unit.id, "to_tile_id": rail_dest, "use_rail": True}]
        )
        engine_ef.submit_planning("GER", 0, [])
        first_pick = engine_ef.state.turn_order_picker_queue[0]
        second_pick = engine_ef.state.turn_order_picker_queue[1]
        engine_ef.pick_turn_order_slot("p1", first_pick, 0)
        res = engine_ef.pick_turn_order_slot("p1", second_pick, 1)
        self.assertEqual(res.round_state.phase, Phase.MOVEMENT)
        res = engine_ef.execute_movement_order("p1", "SOV", 0)
        self.assertEqual(res.movement_order_states["SOV"], ("invalid",))
        self.assertEqual(res.units[("SOV", sov_unit.id)].tile_id, start_tid)

    def test_bomb_tokens_persist_after_morale_and_green_destroys_arm_deployment(self):
        engine = GameEngine.from_scenario({"GER": "p1", "SOV": "p2"}, OfficerAssignments("p1"))
        # Build G1 conflict with GER arm & inf defending, SOV bmr bombing, plus pending GER arm deployment on G1.
        g1_tile = replace(engine.state.tiles["G1"], in_conflict=True)
        sov_bmr = Unit(id="90", tile_id="G1", unit_type=UnitType.AIR_FORCE, strength={"bmr": 1}, used=False)
        units = {**engine.state.units, ("SOV", "90"): sov_bmr}
        engine._state = replace(
            engine._state,
            round_state=RoundState(round_number=1, phase=Phase.COMBAT, officers=OfficerAssignments("p1")),
            tiles={**engine.state.tiles, "G1": g1_tile},
            units=units,
            pending_deployments={"GER": {"G1": {"arm": 1, "inf": 1}}},
        )
        engine.combat_open_session("G1")
        # Set SOV bmr to strategic bombing stance ("战略轰炸")
        bmr_tok = next(t for t in engine.state.combat_sessions["G1"]["tokens"] if t["country_id"] == "SOV")
        engine.combat_set_stance(
            "SOV",
            "G1",
            [{"troop": "bmr", "from_stance": bmr_tok["stance"], "to_stance": "战略轰炸", "count": 1}],
        )
        engine.combat_confirm("GER", "G1", True)
        engine.combat_confirm("SOV", "G1", True)
        # Advance air stage through all alternating dice batches -> bombing
        with patch("server.warroom_server.game.combat_session.roll_d12_batch", return_value={"yellow": 0, "blue": 0, "green": 0, "red": 0, "white": 0, "black": 0}):
            while engine.state.combat_sessions["G1"]["stage"] == "air":
                cur_s = engine.state.combat_sessions["G1"]
                if not cur_s["rolled"]:
                    engine.combat_roll_or_advance("G1", "GER")
                    engine.combat_roll_or_advance("G1", "SOV")
                else:
                    engine.combat_roll_or_advance("G1", "GER")
        self.assertEqual(engine.state.combat_sessions["G1"]["stage"], "bombing")

        # Bombing roll returns green=1 (destroys arm deployment) + white=1 (adds persistent bomb token)
        with patch("server.warroom_server.game.combat_session.roll_d12_batch", return_value={"yellow": 0, "blue": 0, "green": 1, "red": 0, "white": 1, "black": 0}):
            st = engine.combat_roll_or_advance("G1", "GER")
            st = engine.combat_roll_or_advance("G1", "SOV")
            actors = set()
            for batch in range(2):
                if batch:
                    st = engine.combat_roll_or_advance("G1")
                side = st.combat_sessions["G1"]["pending_bombing"]["side"]
                actor, opponent = ("GER", "SOV") if side == "axis" else ("SOV", "GER")
                actors.add(actor)
                with self.assertRaises(ValueError):
                    engine.combat_assign_bombing_die(opponent, "G1", "white", "infrastructure", "")
                engine.combat_assign_bombing_die(actor, "G1", "white", "infrastructure", "")
                target = ("deployment", "arm") if actor == "SOV" else ("miss", "")
                st = engine.combat_assign_bombing_die(actor, "G1", "green", *target)
            self.assertEqual(actors, {"GER", "SOV"})

        self.assertGreaterEqual(st.tiles["G1"].bomb_tokens, 1)
        self.assertFalse(st.tiles["G1"].railway_usable)
        # Green bombing must have destroyed GER's arm in pending_deployments on G1, leaving inf intact
        self.assertEqual(st.pending_deployments.get("GER", {}).get("G1"), {"inf": 1})

        # Even after MORALE apply_status_penalties on healthy GER, bomb_tokens keeps railway/port disabled!
        _, post_morale_tiles, _, _ = apply_status_penalties(
            st.countries,
            st.tiles,
            st.units,
        )
        self.assertFalse(post_morale_tiles["G1"].railway_usable)
        self.assertFalse(post_morale_tiles["G1"].port_usable)
        self.assertGreaterEqual(post_morale_tiles["G1"].bomb_tokens, 1)
        self.assertEqual(
            post_morale_tiles["G1"].production_unit_limit,
            max(0, post_morale_tiles["G1"].victory_points - post_morale_tiles["G1"].bomb_tokens),
        )

    def test_unopposed_air_sea_convoy_is_not_conflict_and_can_raid(self):
        global_path = _PROJECT_ROOT / "warroom/data/global_war.json"
        players = {cid: f"p_{cid}" for cid in ("GER", "ITA", "JPN", "SOV", "UK", "USA", "CHN")}
        engine = GameEngine.from_scenario(
            players, OfficerAssignments("p_GER"), scenario_path=global_path
        )
        # Find a convoy sea tile for UK without units initially
        sea_tid = next(
            tid for tid, t in engine.state.tiles.items()
            if t.is_sea
            and any(c.country_id == "UK" for c in t.convoys)
            and all(u.tile_id != tid for u in engine.state.units.values())
        )
        ger_bmr = Unit(id="98", tile_id=sea_tid, unit_type=UnitType.AIR_FORCE, strength={"bmr": 1}, used=False)
        units = {**engine.state.units, ("GER", "98"): ger_bmr}
        updated_tiles = update_conflict_markers(
            engine.state.tiles, units, engine.state.countries
        )
        self.assertFalse(updated_tiles[sea_tid].in_conflict)

        engine._state = replace(
            engine._state,
            round_state=RoundState(round_number=1, phase=Phase.COMBAT, officers=OfficerAssignments("p_GER")),
            tiles=updated_tiles,
            units=units,
        )
        raids = engine.state._compute_pending_sea_raids()
        self.assertTrue(any(r["sea_tile_id"] == sea_tid for r in raids))
        # Must succeed cleanly without raising
        with patch("server.warroom_server.game.combat_session.roll_d12_batch", return_value={"yellow": 1, "blue": 0, "green": 0, "red": 0, "white": 0, "black": 0}):
            res = engine.execute_sea_raid(sea_tid)
        self.assertIn(sea_tid, res.raided_sea_tiles)

    def test_round_advance_resets_turn_order_slots(self):
        engine = GameEngine.from_scenario({"GER": "p1", "SOV": "p2"}, OfficerAssignments("p1"))
        engine.settle_economy("p1", expected_round=1)
        engine.submit_planning("GER", 0, [])
        engine.submit_planning("SOV", 0, [])
        first_pick = engine.state.turn_order_picker_queue[0]
        second_pick = engine.state.turn_order_picker_queue[1]
        engine.pick_turn_order_slot("p1", first_pick, 0)
        engine.pick_turn_order_slot("p1", second_pick, 1)
        # Complete phases up to end of round
        if engine.state.round_state.phase == Phase.CARRIER_AIRCRAFT:
            engine.finish_carrier_phase("p1")
        if engine.state.round_state.phase == Phase.COMBAT:
            engine.finish_combat_phase("p1")
        if engine.state.round_state.phase == Phase.REFIT_DEPLOY:
            engine.finish_refit_phase("p1")
        if engine.state.round_state.phase == Phase.MORALE:
            engine.resolve_morale("p1")
        if engine.state.morale_resolving_penalties:
            engine.finish_morale_penalties("p1")
        engine.submit_production("p1", "GER", {})
        engine.submit_production("p1", "SOV", {})
        if engine.state.round_state.phase == Phase.PRODUCTION and engine.state.production_assigning:
            engine.finish_production_assignment("p1")
        # Round 2 must reset turn_order to (None, None)!
        self.assertEqual(engine.state.round_state.round_number, 2)
        self.assertEqual(engine.state.turn_order, (None, None))

    def test_transport_security_host_handoff_spoofing_and_frame_limit(self):
        rm = RoomManager()
        s1 = ClientSession(player_id="p1", room_manager=rm)
        s2 = ClientSession(player_id="p2", room_manager=rm)
        # Simulate live client tracking via dummy writer tokens
        w1 = object()
        w2 = object()
        s1._writer = w1  # type: ignore[assignment]
        s2._writer = w2  # type: ignore[assignment]

        lobby = s1.handle_message({"type": "create_room", "player_name": "Host"})["lobby"]
        room_id = lobby["room_id"]
        # Spoofing p1 while w1 is connected must raise PermissionError
        with self.assertRaises(PermissionError):
            s2.handle_message({"type": "join_room", "room_id": room_id, "player_name": "Attacker", "player_id": "p1"})

        s2.handle_message({"type": "join_room", "room_id": room_id, "player_name": "Guest"})
        s1.handle_message({"type": "select_room_country", "country_id": "GER", "claim": True})
        s2.handle_message({"type": "select_room_country", "country_id": "SOV", "claim": True})
        s1.handle_message({"type": "start_room_match"})

        # Non-object payload & invalid bool/string oil_bid must raise ValueError cleanly
        with self.assertRaises(ValueError):
            s1.handle_message(["invalid", "payload"])  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            s1.handle_message({"type": "submit_planning", "country_id": "GER", "oil_bid": True, "orders": []})
        with self.assertRaises(ValueError):
            s1.handle_message({"type": "submit_planning", "country_id": "GER", "oil_bid": "2", "orders": []})

        # Non-host p2 cannot deduct GER resources or forge battle resolution
        with self.assertRaises(PermissionError):
            s2.handle_message({"type": "deduct_country_resources", "country_id": "GER", "deltas": {"oil": 1}})
        with self.assertRaises(PermissionError):
            s2.handle_message({"type": "destroy_tile_infrastructure", "tile_id": "G1"})
        with self.assertRaises(PermissionError):
            s2.handle_message({"type": "resolve_tile_battle", "tile_id": "G1", "surviving_units": []})
        # Non-participant cannot open combat session on G1 (only GER units/ownership there)
        room = s1.room
        assert room is not None and room.engine is not None
        room.engine._state = replace(
            room.engine.state,
            round_state=RoundState(round_number=1, phase=Phase.COMBAT, officers=room.engine.state.round_state.officers),
        )
        with self.assertRaises(PermissionError):
            s2.handle_message({"type": "combat_open_session", "tile_id": "G1"})

        # When host p1 leaves, p2 becomes room.host_player_id and can advance global round phases!
        s1.handle_message({"type": "leave_room"})
        self.assertEqual(room.host_player_id, "p2")

        # Oversized WebSocket frame header (> 16 MiB) must be rejected immediately
        huge_len = 20 * 1024 * 1024
        frame_hdr = bytes([0x82, 127]) + struct.pack("!Q", huge_len)

        class _MemoryReader:
            def __init__(self, data: bytes) -> None:
                self._buf = data
                self._pos = 0

            async def readexactly(self, n: int) -> bytes:
                chunk = self._buf[self._pos : self._pos + n]
                self._pos += n
                if len(chunk) < n:
                    raise asyncio.IncompleteReadError(chunk, n)
                return chunk

        coro = read_ws_frame(_MemoryReader(frame_hdr))  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            try:
                coro.send(None)
            except StopIteration:
                pass
            finally:
                coro.close()

    def test_land_tile_captured_when_defender_only_has_air_left(self) -> None:
        engine = GameEngine.from_scenario(
            {"GER": "p1", "SOV": "p2"},
            OfficerAssignments("p1"),
        )
        # Put GER army + SOV air on SOV's tile R4 during COMBAT phase.
        st = engine.state
        units = dict(st.units)
        ger_army = Unit(id="901", tile_id="R4", unit_type=UnitType.ARMY, strength={"inf": 2}, used=True)
        sov_air = Unit(id="902", tile_id="R4", unit_type=UnitType.AIR_FORCE, strength={"ftr": 1}, used=False)
        units[("GER", "901")] = ger_army
        units[("SOV", "902")] = sov_air
        countries = dict(st.countries)
        countries["GER"] = replace(countries["GER"], unit_ids=[*countries["GER"].unit_ids, "901"])
        countries["SOV"] = replace(countries["SOV"], unit_ids=[*countries["SOV"].unit_ids, "902"])
        tiles = dict(st.tiles)
        tiles["R4"] = replace(tiles["R4"], in_conflict=True, conflict_flipped=False)
        engine._state = replace(
            st,
            round_state=RoundState(round_number=1, phase=Phase.COMBAT, officers=st.round_state.officers),
            countries=countries,
            tiles=tiles,
            units=units,
        )
        # After battle, GER army, GER air, and SOV air survive (SOV has no army left on R4).
        ger_air = Unit(id="903", tile_id="R4", unit_type=UnitType.AIR_FORCE, strength={"ftr": 1}, used=False)
        units[("GER", "903")] = ger_air
        countries["GER"] = replace(countries["GER"], unit_ids=[*countries["GER"].unit_ids, "903"])
        engine._state = replace(engine.state, countries=countries, units=units)
        after = engine.resolve_tile_battle(
            "R4",
            [
                {"country_id": "GER", "unit_id": "901", "strength": {"inf": 2}},
                {"country_id": "GER", "unit_id": "903", "strength": {"ftr": 1}},
                {"country_id": "SOV", "unit_id": "902", "strength": {"ftr": 1}},
            ],
        )
        self.assertIn("R4", after.countries["GER"].tile_ids)
        self.assertNotIn("R4", after.countries["SOV"].tile_ids)
        # Conflict marker must be removed immediately since only SOV air remains.
        self.assertFalse(after.tiles["R4"].in_conflict)
        # GER air can immediately land on R4; SOV air cannot.
        from warroom_server.game.refit import valid_air_landing_tiles
        ger_valid = valid_air_landing_tiles(after.units[("GER", "903")], "GER", after.countries, after.tiles, after.units)
        sov_valid = valid_air_landing_tiles(after.units[("SOV", "902")], "SOV", after.countries, after.tiles, after.units)
        self.assertIn("R4", ger_valid)
        self.assertNotIn("R4", sov_valid)
        # Battle report should also include remaining_units.
        self.assertTrue(after.battle_reports)
        rep = after.battle_reports[-1]
        self.assertEqual(rep["remaining_units"].get("GER"), {"inf": 2, "ftr": 1})
        self.assertEqual(rep["remaining_units"].get("SOV"), {"ftr": 1})

    def test_execute_movement_order_with_player_chosen_leave_strength(self) -> None:
        engine = GameEngine.from_scenario(
            {"GER": "p1", "SOV": "p2"},
            OfficerAssignments("p1"),
        )
        st = engine.state
        units = dict(st.units)
        # Clear G4 so only our test units are on G4 (GER mixed army of 2 inf + 1 arm, SOV army of 1 inf -> must_leave = 1)
        units = {k: u for k, u in units.items() if u.tile_id != "G4"}
        units[("GER", "910")] = Unit(id="910", tile_id="G4", unit_type=UnitType.ARMY, strength={"inf": 2, "arm": 1}, used=False)
        units[("SOV", "911")] = Unit(id="911", tile_id="G4", unit_type=UnitType.ARMY, strength={"inf": 1}, used=False)
        countries = dict(st.countries)
        countries["GER"] = replace(countries["GER"], unit_ids=[u for u in countries["GER"].unit_ids if ("GER", u) in units] + ["910"])
        countries["SOV"] = replace(countries["SOV"], unit_ids=[u for u in countries["SOV"].unit_ids if ("SOV", u) in units] + ["911"])
        engine._state = replace(
            st,
            round_state=RoundState(round_number=1, phase=Phase.MOVEMENT, officers=st.round_state.officers),
            countries=countries,
            units=units,
            turn_order=("GER", "SOV"),
            movement_turn_index=0,
            planning_orders={"GER": [{"unit_id": "910", "to_tile_id": "G1"}], "SOV": []},
            movement_order_states={"GER": ("pending",), "SOV": ()},
        )
        self.assertEqual(engine.state.to_snapshot("p2")["movement_pin_info"], {})
        snap = engine.state.to_snapshot("p1")
        self.assertIn("0", snap["movement_pin_info"])
        self.assertEqual(snap["movement_pin_info"]["0"]["must_leave"], 1)
        self.assertEqual(snap["movement_pin_info"]["0"]["strength"], {"inf": 2, "arm": 1})

        # Player explicitly chooses to leave the tank ("arm": 1) behind instead of default infantry.
        after = engine.execute_movement_order("p1", "GER", 0, leave_strength={"arm": 1})
        moved_unit = after.units[("GER", "910")]
        self.assertEqual(moved_unit.tile_id, "G1")
        self.assertEqual(moved_unit.strength, {"inf": 2})
        left_units = [
            u for (cid, uid), u in after.units.items()
            if cid == "GER" and uid != "910" and u.tile_id == "G4"
        ]
        self.assertEqual(len(left_units), 1)
        self.assertEqual(left_units[0].strength, {"arm": 1})

    def test_victory_checked_after_all_combat_and_ignores_contested_capitals(self) -> None:
        engine = GameEngine.from_scenario(
            {"GER": "p1", "SOV": "p2"},
            OfficerAssignments("p1"),
        )
        st = engine.state
        # Put both G1 and R1 in conflict in COMBAT phase.
        units = {k: u for k, u in st.units.items() if u.tile_id not in ("G1", "R1")}
        units[("SOV", "920")] = Unit(id="920", tile_id="G1", unit_type=UnitType.ARMY, strength={"arm": 2}, used=False)
        units[("GER", "921")] = Unit(id="921", tile_id="G1", unit_type=UnitType.ARMY, strength={"inf": 1}, used=False)
        units[("GER", "922")] = Unit(id="922", tile_id="R1", unit_type=UnitType.ARMY, strength={"arm": 2}, used=False)
        units[("SOV", "923")] = Unit(id="923", tile_id="R1", unit_type=UnitType.ARMY, strength={"inf": 2}, used=False)
        countries = dict(st.countries)
        countries["GER"] = replace(
            countries["GER"],
            unit_ids=[u for u in countries["GER"].unit_ids if ("GER", u) in units] + ["921", "922"],
        )
        countries["SOV"] = replace(
            countries["SOV"],
            unit_ids=[u for u in countries["SOV"].unit_ids if ("SOV", u) in units] + ["920", "923"],
        )
        tiles = dict(st.tiles)
        tiles["G1"] = replace(tiles["G1"], in_conflict=True, conflict_flipped=False)
        tiles["R1"] = replace(tiles["R1"], in_conflict=True, conflict_flipped=False)
        engine._state = replace(
            st,
            round_state=RoundState(round_number=1, phase=Phase.COMBAT, officers=st.round_state.officers),
            countries=countries,
            tiles=tiles,
            units=units,
        )

        # 1. Resolving G1 first (SOV captures G1) must NOT prematurely declare Allies win while R1 is unresolved.
        after_g1 = engine.resolve_tile_battle(
            "G1",
            [{"country_id": "SOV", "unit_id": "920", "strength": {"arm": 2}}],
        )
        self.assertIn("G1", after_g1.countries["SOV"].tile_ids)
        self.assertIsNone(after_g1.game_winner)

        # 2. If R1 remains contested (both sides survive), finishing combat phase must NOT declare victory.
        after_r1_tie = engine.resolve_tile_battle(
            "R1",
            [
                {"country_id": "GER", "unit_id": "922", "strength": {"arm": 1}},
                {"country_id": "SOV", "unit_id": "923", "strength": {"inf": 1}},
            ],
        )
        self.assertTrue(after_r1_tie.tiles["R1"].in_conflict)
        self.assertIsNone(after_r1_tie.game_winner)
        # After G1 falls the German Baltic fleet can raid its coastal convoy.
        engine.execute_sea_raid("A-5")
        after_combat_contested = engine.finish_combat_phase("p1")
        self.assertIsNone(after_combat_contested.game_winner)

        # 3. When SOV cleanly holds both G1 and R1 (neither in conflict), finish_combat_phase declares Allies win.
        engine2 = GameEngine.from_scenario({"GER": "p1", "SOV": "p2"}, OfficerAssignments("p1"))
        st2 = engine2.state
        u2 = {k: u for k, u in st2.units.items() if u.tile_id != "G1"}
        u2[("SOV", "930")] = Unit(id="930", tile_id="G1", unit_type=UnitType.ARMY, strength={"arm": 2}, used=False)
        c2 = dict(st2.countries)
        c2["GER"] = replace(c2["GER"], unit_ids=[u for u in c2["GER"].unit_ids if ("GER", u) in u2])
        c2["SOV"] = replace(c2["SOV"], unit_ids=[u for u in c2["SOV"].unit_ids if ("SOV", u) in u2] + ["930"])
        t2 = dict(st2.tiles)
        t2["G1"] = replace(t2["G1"], in_conflict=True, conflict_flipped=False)
        engine2._state = replace(
            st2,
            round_state=RoundState(round_number=1, phase=Phase.COMBAT, officers=st2.round_state.officers),
            countries=c2,
            tiles=t2,
            units=u2,
        )
        engine2.resolve_tile_battle("G1", [{"country_id": "SOV", "unit_id": "930", "strength": {"arm": 2}}])
        self.assertIsNone(engine2.state.game_winner)
        # After G1 falls the German Baltic fleet can raid its coastal convoy.
        engine2.execute_sea_raid("A-5")
        ended = engine2.finish_combat_phase("p1")
        self.assertEqual(ended.game_winner, "allies")


if __name__ == "__main__":
    unittest.main()
