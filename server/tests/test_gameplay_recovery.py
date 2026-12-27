import json
import unittest
from dataclasses import replace

from server.warroom_server.game.combat_session import open_combat_session
from server.warroom_server.game.engine import GameEngine
from server.warroom_server.game.models import Unit, UnitType
from server.warroom_server.game.phases import Phase
from server.warroom_server.game.save_load import deserialize_match_state, serialize_match_state
from server.warroom_server.transport import ClientSession, RoomManager


def global_state(phase):
    session = ClientSession(player_id="p", room_manager=RoomManager())
    session.handle_message({"type": "start_solo", "country_id": "CHN", "scenario_id": "global_war"})
    state = session.engine.state
    return replace(state, turn_order=tuple(state.countries), round_state=replace(state.round_state, phase=phase))


def coalition_battle():
    state = global_state(Phase.COMBAT)
    tiles = dict(state.tiles)
    tiles["R2"] = replace(tiles["R2"], in_conflict=True, conflict_flipped=False)
    units = {key: u for key, u in state.units.items() if u.tile_id != "R2"}
    for cid in ("GER", "ITA", "SOV"):
        units[cid, "910"] = Unit("910", "R2", UnitType.ARMY, {"inf": 2}, False)
    countries = {cid: replace(c, unit_ids=[uid for owner, uid in units if owner == cid])
                 for cid, c in state.countries.items()}
    session = open_combat_session("R2", tiles["R2"], units)
    session["stage"] = "done"
    for tok in session["tokens"]:
        if tok["country_id"] == "SOV":
            tok["hp"] = 0
    return replace(state, tiles=tiles, countries=countries, units=units, combat_sessions={"R2": session})


class GameplayRecoveryTests(unittest.TestCase):
    def test_restore_missing_pacific_links_in_old_save(self):
        state = global_state(Phase.REFIT_DEPLOY)
        data = serialize_match_state(state)
        tiles = data["state"]["tiles"]
        tiles["J5"]["neighbor_ids"].remove("J6")
        tiles["J6"]["neighbor_ids"].remove("J5")
        tiles["P-17"]["neighbor_ids"].remove("P-13")
        restored, _ = deserialize_match_state(data)
        for tid in ("J5", "J6", "P-13", "P-17"):
            self.assertEqual(restored.tiles[tid].neighbor_ids, state.tiles[tid].neighbor_ids)

    def test_only_landing_zone_is_contested_friendly_land(self):
        state = global_state(Phase.COMBAT)
        key = ("GER", "11")
        for owner in ("GER", "ITA"):
            with self.subTest(owner=owner):
                target = state.countries[owner].tile_ids[0]
                units = dict(state.units)
                units[key] = replace(units[key], tile_id="R2", used=True)
                enemy = next(k for k, u in units.items() if k[0] == "SOV" and u.unit_type == UnitType.ARMY)
                units[enemy] = replace(units[enemy], tile_id=target)
                tiles = {tid: replace(t, conflict_flipped=t.in_conflict) for tid, t in state.tiles.items()}
                tiles["R2"] = replace(tiles["R2"], neighbor_ids=[target])
                tiles[target] = replace(tiles[target], neighbor_ids=["R2"], in_conflict=True, conflict_flipped=True)
                engine = GameEngine(replace(state, tiles=tiles, units=units))
                for raid in engine.state._compute_pending_sea_raids():
                    engine.execute_sea_raid(raid["sea_tile_id"])
                refit = engine.finish_combat_phase("p")
                self.assertIn(key, refit.units)
                pending = refit.to_snapshot()["refit_pending_air"]
                entry = next(a for a in pending if (a["country_id"], a["unit_id"]) == key)
                self.assertEqual(entry["valid_tiles"], [target])
                with self.assertRaises(ValueError):
                    engine.land_air_unit(*key, "R2")
                landed = engine.land_air_unit(*key, target)
                self.assertEqual(landed.units[key].tile_id, target)
                self.assertTrue(landed.tiles[target].in_conflict)
                self.assertEqual(engine.undo_air_action(*key).units[key], units[key])

    def test_landing_undo_reload_and_reorganization(self):
        state = global_state(Phase.REFIT_DEPLOY)
        units = dict(state.units)
        key = ("GER", "11")
        units[key] = replace(units[key], used=True)
        engine = GameEngine(replace(state, units=units))
        landed = engine.land_air_unit(*key, "G4")
        restored, _ = deserialize_match_state(json.loads(json.dumps(serialize_match_state(landed))))
        engine = GameEngine(restored)
        with self.assertRaises(ValueError):
            engine.undo_air_action("ITA", "11")
        self.assertEqual(engine.undo_air_action(*key).units[key], units[key])
        with self.assertRaises(ValueError):
            engine.undo_air_action(*key)
        engine.land_air_unit(*key, "G4")
        engine.merge_units("GER", "14", "11")
        with self.assertRaises(ValueError):
            engine.undo_air_action(*key)

    def test_carrier_undo_preserves_other_fleets_after_save(self):
        state = global_state(Phase.CARRIER_AIRCRAFT)
        engine = GameEngine(replace(state, carrier_pending_fleets=(("ITA", "1"), ("JPN", "1"))))
        first = engine.dispatch_carrier_aircraft("p", "ITA", "1", "M-2")
        second = engine.dispatch_carrier_aircraft("p", "JPN", "1", "P-1")
        restored, _ = deserialize_match_state(json.loads(json.dumps(serialize_match_state(second))))
        engine = GameEngine(restored)
        undone = engine.undo_air_action("JPN", second.air_actions[-1][1])
        self.assertEqual(undone.units, first.units)
        self.assertEqual(undone.air_actions, first.air_actions)
        self.assertEqual(undone.carrier_pending_fleets, (("JPN", "1"),))

    def test_mobilization_capacity_undo_save_and_next_round(self):
        state = global_state(Phase.PRODUCTION)
        engine = GameEngine(replace(state, production_assigning=True, production_pool={"CHN": {"inf": 3}}))
        first = engine.assign_production_unit("CHN", "C4", "inf", 2)
        uid = first.mobilized_infantry["C4"]
        self.assertEqual(first.units["CHN", uid].strength, {"inf": 2})
        self.assertNotIn("C4", first.pending_deployments["CHN"])
        with self.assertRaises(ValueError):
            engine.assign_production_unit("CHN", "C4", "inf")
        restored, _ = deserialize_match_state(json.loads(json.dumps(serialize_match_state(first))))
        engine = GameEngine(restored)
        engine.unassign_production_unit("CHN", "C4", "inf")
        self.assertEqual(engine.state.units["CHN", uid].strength, {"inf": 1})
        engine.unassign_production_unit("CHN", "C4", "inf")
        self.assertNotIn(("CHN", uid), engine.state.units)
        self.assertNotIn(uid, engine.state.countries["CHN"].unit_ids)
        engine.assign_production_unit("CHN", "C4", "inf", 2)
        engine.assign_production_unit("CHN", "C1", "inf")
        ids = list(engine.state.mobilized_infantry.values())
        final = engine.finish_production_assignment("p")
        self.assertFalse(final.mobilized_infantry)
        self.assertEqual(sum(final.units["CHN", i].strength["inf"] for i in ids), 3)
        self.assertEqual(final.round_state.phase, Phase.PLANNING)

    def test_coalition_chooses_once_after_reload(self):
        engine = GameEngine(coalition_battle())
        pending = engine.combat_finalize("R2", "SOV")
        self.assertEqual(pending.combat_sessions["R2"]["controller_candidates"], ["GER", "ITA"])
        self.assertIn("R2", pending.countries["SOV"].tile_ids)
        self.assertFalse(pending.battle_reports)
        restored, _ = deserialize_match_state(json.loads(json.dumps(serialize_match_state(pending))))
        engine = GameEngine(restored)
        for actor, choice in [("SOV", "GER"), ("GER", "JPN"), ("ITA", "GER")]:
            with self.assertRaises(ValueError):
                engine.combat_finalize("R2", actor, controller=choice, medals=["GER"])
        for invalid in ([], ["GER", "ITA"], ["SOV"], ["JPN"], "GER", [1]):
            with self.assertRaises(ValueError):
                engine.combat_finalize("R2", "GER", controller="ITA", medals=invalid)
        self.assertIs(engine.state, restored)
        final = engine.combat_finalize("R2", "GER", controller="ITA", medals=["GER"])
        self.assertEqual(final.countries["GER"].medals, pending.countries["GER"].medals + 1)
        self.assertEqual(final.countries["ITA"].medals, pending.countries["ITA"].medals)
        self.assertIn("R2", final.countries["ITA"].tile_ids)
        self.assertNotIn("R2", final.countries["SOV"].tile_ids)
        self.assertEqual(final.battle_reports[-1]["captured_by"], "ITA")
        self.assertEqual(final.casualty_totals(), {"axis": 0, "allies": 2})
        with self.assertRaises(ValueError):
            engine.combat_finalize("R2", "ITA", controller="GER")
        self.assertEqual(len(engine.state.battle_reports), 1)

    def test_legacy_pending_territory_rebuilds_medals_without_resolving(self):
        engine = GameEngine(coalition_battle())
        pending = engine.combat_finalize("R2", "SOV")
        data = serialize_match_state(pending)
        session = data["state"]["combat_sessions"]["R2"]
        for field in ("allocation_participants", "medal_candidates", "medal_count"):
            session.pop(field)
        restored, _ = deserialize_match_state(data)
        self.assertEqual(restored.version, pending.version)
        self.assertFalse(restored.battle_reports)
        self.assertEqual(restored.combat_sessions["R2"]["medal_count"], 1)
        self.assertEqual(restored.combat_sessions["R2"]["medal_candidates"], ["GER", "ITA"])
        self.assertIn("R2", restored.countries["SOV"].tile_ids)

    def test_eliminated_first_participant_decides_and_can_receive_capital_medals(self):
        state = coalition_battle()
        for token in state.combat_sessions["R2"]["tokens"]:
            if token["country_id"] == "ITA":
                token["hp"] = 0
        state = replace(state, turn_order=("ITA", "GER", *state.turn_order[2:]),
                        tiles={**state.tiles, "R2": replace(state.tiles["R2"], is_capital=True)})
        engine = GameEngine(state)
        engine.transfer_country("ITA", "first")
        engine.transfer_country("GER", "second")
        pending = engine.combat_finalize("R2", "SOV")
        session = pending.to_snapshot()["combat_sessions"]["R2"]
        self.assertEqual(session["allocation_actor"], "ITA")
        self.assertEqual(session["controller_candidates"], ["GER"])
        self.assertEqual(session["medal_count"], 3)
        medals = ["ITA", "GER", "ITA"]
        with self.assertRaises(ValueError):
            engine.combat_finalize("R2", "GER", controller="GER", medals=medals)
        with self.assertRaises(ValueError):
            engine.combat_finalize("R2", "ITA", controller="ITA", medals=medals)
        result = engine.combat_finalize("R2", "ITA", controller="GER", medals=medals)
        self.assertNotIn(("ITA", "910"), result.units)
        self.assertIn("R2", result.countries["GER"].tile_ids)
        self.assertEqual(result.countries["ITA"].medals, state.countries["ITA"].medals + 2)
        self.assertEqual(result.battle_reports[-1]["medals_awarded"], {"ITA": 2, "GER": 1})

    def test_restoration_does_not_award_absent_original_owner(self):
        state = global_state(Phase.COMBAT)
        for tid, owner in [("G6", "SOV"), ("G7", "SOV"), ("J3", "CHN"), ("J4", "CHN"), ("J5", "CHN")]:
            with self.subTest(tile=tid):
                units = {k: u for k, u in state.units.items() if u.tile_id != tid}
                units["USA", "910"] = Unit("910", tid, UnitType.ARMY, {"inf": 1}, False)
                engine = GameEngine(replace(state, units=units))
                result = engine.resolve_tile_battle(tid, [
                    {"country_id": "USA", "unit_id": "910", "strength": {"inf": 1}}
                ])
                self.assertIn(tid, result.countries[owner].tile_ids)
                self.assertEqual(result.countries[owner].medals, state.countries[owner].medals)
                self.assertEqual(result.countries["USA"].medals, state.countries["USA"].medals + 1)

    def test_casualty_archive_survives_refit_and_save(self):
        state = global_state(Phase.REFIT_DEPLOY)
        losses = {"GER": {"inf": 2, "arm": 1}, "ITA": {"inf": 1}, "CHN": {"inf": 2}, "USA": {"BB": 1}}
        engine = GameEngine(replace(state, round_casualties=losses))
        self.assertEqual(engine.state.to_snapshot()["casualty_totals"]["1"], {"axis": 4, "allies": 3})
        after = engine.finish_refit_phase("p")
        self.assertFalse(after.round_casualties)
        restored, _ = deserialize_match_state(json.loads(json.dumps(serialize_match_state(after))))
        self.assertEqual(restored.to_snapshot()["casualty_totals"]["1"], {"axis": 4, "allies": 3})

    def test_rejoin_and_claim_only_unattended_countries(self):
        manager = RoomManager()
        def connect(pid):
            return ClientSession(player_id=pid, room_manager=manager, writer=object())
        host, guest, replacement = map(connect, ("host", "guest", "new"))
        room = host.handle_message({"type": "create_room", "scenario_id": "global_war"})["lobby"]
        join = {"type": "join_room", "room_id": room["room_id"]}
        token = guest.handle_message({**join, "player_name": "小林"})["lobby"]["reconnect_token"]
        select = {"type": "select_room_country", "country_id": "SOV"}
        guest.handle_message(select)
        host.handle_message({**select, "country_id": "GER"})
        host.handle_message({"type": "start_room_match"})
        snap = replacement.handle_message({**join, "player_name": "小王"})["state"]
        self.assertEqual(snap["countries"]["SOV"]["player_name"], "小林")
        self.assertEqual(snap["countries"]["USA"]["player_name"], "")
        self.assertNotIn("SOV", snap["available_countries"])
        with self.assertRaises(PermissionError):
            replacement.handle_message(select)
        guest._leave_current_room()
        self.assertIn("SOV", replacement.handle_message({"type": "get_state"})["state"]["available_countries"])
        replacement.handle_message(select)
        replacement.handle_message({**select, "country_id": "USA"})
        back = connect("back")
        snap = back.handle_message({**join, "player_id": "guest", "reconnect_token": token})["state"]
        self.assertEqual(snap["countries"]["SOV"]["player_id"], "new")
        self.assertEqual(snap["countries"]["SOV"]["player_name"], "小王")
        self.assertEqual(snap["countries"]["USA"]["player_id"], "new")
        self.assertNotIn("GER", snap["available_countries"])
        with self.assertRaises(PermissionError):
            back.handle_message(select)
        self.assertIn("SOV", replacement.handle_message(select)["state"]["available_countries"])
