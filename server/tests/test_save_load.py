import json
import unittest
from unittest.mock import patch

from server.warroom_server.game.engine import GameEngine
from server.warroom_server.game.save_load import deserialize_match_state, serialize_match_state
from server.warroom_server.transport import ClientSession, RoomManager


class SaveLoadTest(unittest.TestCase):
    def test_match_id_survives_reload_and_is_generated_for_legacy_saves(self):
        session = ClientSession(player_id="p", room_manager=RoomManager())
        session.handle_message({"type": "start_solo", "country_id": "GER"})
        data = session.handle_message({"type": "export_save"})["save_data"]
        restored, _ = deserialize_match_state(data)
        self.assertEqual(restored.match_id, data["match_id"])
        original_id = data.pop("match_id")
        legacy, _ = deserialize_match_state(data)
        self.assertNotEqual(legacy.match_id, original_id)
        self.assertEqual(legacy.match_id, serialize_match_state(legacy)["match_id"])

    def test_saved_lobby_is_reusable_after_snapshot_failure(self):
        session = ClientSession(player_id="host", room_manager=RoomManager())
        session.handle_message({"type": "start_solo", "country_id": "GER"})
        data = session.handle_message({"type": "export_save"})["save_data"]
        session.handle_message({"type": "create_room_from_save", "save_data": data})
        session.handle_message({"type": "select_room_country", "country_id": "GER", "claim": True})
        with patch.object(type(session.room.saved_state), "to_snapshot", side_effect=ValueError("bad view")):
            with self.assertRaisesRegex(ValueError, "bad view"):
                session.handle_message({"type": "start_room_match"})
        self.assertIsNone(session.room.engine)
        session.handle_message({"type": "select_room_country", "country_id": "SOV", "claim": True})
        self.assertEqual(session.handle_message({"type": "start_room_match"})["type"], "state_snapshot")

    def test_continue_after_roundtrip_at_each_phase(self):
        session = ClientSession(player_id="p", room_manager=RoomManager())
        session.handle_message({"type": "start_solo", "country_id": "GER"})
        engine = session.engine
        engine.submit_planning("GER", 1, [{"unit_id": "01", "to_tile_id": "A-4"}])
        engine.submit_planning("SOV", 0, [])
        for action in (
            lambda e: e.pick_turn_order_slot("p", "GER", 0),
            lambda e: e.pick_turn_order_slot("p", "SOV", 1),
            lambda e: e.skip_movement_order("p", "GER", 0),
            lambda e: e.finish_combat_phase("p"),
            lambda e: e.finish_refit_phase("p"),
            lambda e: e.resolve_morale("p"),
            lambda e: e.submit_production("p", "GER", {"inf": 1}),
            lambda e: e.submit_production("p", "SOV", {}),
        ):
            payload = json.loads(json.dumps(serialize_match_state(engine.state), sort_keys=True))
            restored, _ = deserialize_match_state(payload)
            self.assertEqual(restored, engine.state)
            engine = GameEngine(restored)
            action(engine)
        self.assertTrue(engine.state.production_assigning)
        self.assertEqual(engine.state.production_pool["GER"]["inf"], 1)

    def test_solo_country_survives_sorted_json_and_legacy_saves(self):
        session = ClientSession(player_id="original", room_manager=RoomManager())
        session.handle_message({"type": "start_solo", "country_id": "SOV"})
        data = json.loads(json.dumps(session.handle_message({"type": "export_save"})["save_data"], sort_keys=True))
        for selected, expected in [(None, "SOV"), ("GER", "GER"), ("SOV", "SOV")]:
            with self.subTest(selected=selected):
                if selected:
                    data["selected_country_id"] = selected
                new = ClientSession(player_id="new", room_manager=RoomManager())
                snap = new.handle_message({"type": "start_solo_from_save", "save_data": data})["state"]
                self.assertEqual(snap["selected_country_id"], expected)
                self.assertEqual(snap["countries"][expected]["player_id"], "new")

    def test_invalid_state_does_not_replace_active_match_or_create_room(self):
        session = ClientSession(player_id="solo", room_manager=RoomManager())
        session.handle_message({"type": "start_solo", "country_id": "GER"})
        original = session.engine
        for change in (
            lambda s: s.pop("units"),
            lambda s: s.clear(),
            lambda s: s.update(units=[]),
            lambda s: s.update(tiles={}),
            lambda s: s["tiles"]["G1"].update(original_country_id="missing"),
            lambda s: s["units"][0].update(tile_id="missing"),
            lambda s: s["units"].append(s["units"][0]),
            lambda s: s["countries"].pop("SOV"),
            lambda s: s.update(turn_order=["GER", "GER"]),
            lambda s: s["round_state"].update(phase="MOVEMENT"),
            lambda s: s["round_state"].update(phase="UNKNOWN"),
        ):
            data = session.handle_message({"type": "export_save"})["save_data"]
            change(data["state"])
            for action in ("start_solo_from_save", "create_room_from_save"):
                with self.assertRaises(ValueError):
                    session.handle_message({"type": action, "save_data": data})
                self.assertIs(session.engine, original)
                self.assertIsNone(session.room)

    def test_cancelled_planning_can_be_loaded(self):
        session = ClientSession(player_id="solo", room_manager=RoomManager())
        session.handle_message({"type": "start_solo", "country_id": "GER"})
        session.handle_message({"type": "submit_planning", "country_id": "GER", "oil_bid": 1, "orders": []})
        session.handle_message({"type": "cancel_planning", "country_id": "GER"})
        data = session.handle_message({"type": "export_save"})["save_data"]
        snap = session.handle_message({"type": "start_solo_from_save", "save_data": data})["state"]
        self.assertNotIn("GER", snap["confirmed_countries"])

    def test_solo_export_and_reload_mid_match(self) -> None:
        session = ClientSession(player_id="solo_p1", room_manager=RoomManager())
        snap0 = session.handle_message({
            "type": "start_solo",
            "scenario_id": "eastern_front",
            "country_id": "GER",
        })
        self.assertEqual(snap0["state"]["phase"], "PLANNING")
        self.assertEqual(snap0["state"]["round_number"], 1)

        # Submit GER planning bid + order so state is non-trivial.
        ger_units = [
            u for u in snap0["state"]["units"].values()
            if u["country_id"] == "GER" and u["unit_type"] == "army"
        ]
        self.assertTrue(ger_units)
        u0 = ger_units[0]
        session.handle_message({
            "type": "submit_planning",
            "country_id": "GER",
            "oil_bid": 2,
            "orders": [{"unit_id": u0["id"], "from_tile": u0["tile_id"], "to_tile": u0["tile_id"]}],
        })

        exported = session.handle_message({"type": "export_save", "name": "东线测试存档"})
        self.assertEqual(exported["type"], "save_exported")
        save_data = exported["save_data"]
        # Ensure JSON round-trip works cleanly.
        raw_json = json.dumps(save_data, ensure_ascii=False)
        parsed = json.loads(raw_json)
        self.assertEqual(parsed["name"], "东线测试存档")
        self.assertEqual(parsed["mode"], "solo")
        self.assertEqual(parsed["scenario_id"], "eastern_front")

        # Restore into a brand new solo session.
        session2 = ClientSession(player_id="solo_p2", room_manager=RoomManager())
        snap_loaded = session2.handle_message({
            "type": "start_solo_from_save",
            "save_data": parsed,
        })
        self.assertEqual(snap_loaded["type"], "state_snapshot")
        self.assertEqual(snap_loaded["state"]["scenario_id"], "eastern_front")
        self.assertEqual(snap_loaded["state"]["phase"], "PLANNING")
        self.assertEqual(snap_loaded["state"]["planning_bids"].get("GER"), 2)
        self.assertEqual(len(snap_loaded["state"]["planning_orders"].get("GER", [])), 1)
        self.assertFalse(snap_loaded["state"]["is_multiplayer"])

        # Verify restored session can continue playing (SOV submits planning -> advances to turn order).
        snap_next = session2.handle_message({
            "type": "submit_planning",
            "country_id": "SOV",
            "oil_bid": 1,
            "orders": [],
        })
        self.assertEqual(snap_next["state"]["pending_turn_order_country"], "GER")

    def test_multiplayer_save_and_create_room_from_save(self) -> None:
        rm = RoomManager()
        host = ClientSession(player_id="host_1", room_manager=rm)
        guest = ClientSession(player_id="guest_1", room_manager=rm)

        lobby = host.handle_message({
            "type": "create_room",
            "player_name": "房主A",
            "scenario_id": "eastern_front",
        })["lobby"]
        room_id = lobby["room_id"]
        guest.handle_message({"type": "join_room", "room_id": room_id, "player_name": "玩家B"})
        host.handle_message({"type": "select_room_country", "country_id": "GER", "claim": True})
        guest.handle_message({"type": "select_room_country", "country_id": "SOV", "claim": True})
        host.handle_message({"type": "start_room_match"})

        # Advance to turn order by submitting both bids.
        host.handle_message({"type": "submit_planning", "country_id": "GER", "oil_bid": 3, "orders": []})
        guest.handle_message({"type": "submit_planning", "country_id": "SOV", "oil_bid": 1, "orders": []})

        # Non-host cannot export save in multiplayer.
        with self.assertRaises(PermissionError):
            guest.handle_message({"type": "export_save", "name": "偷存档"})

        # Host exports save.
        exported = host.handle_message({"type": "export_save", "name": "多人东线R1"})
        save_data = json.loads(json.dumps(exported["save_data"]))
        self.assertEqual(save_data["mode"], "multiplayer")

        # Create a brand new room from the save with different player IDs & swapped countries!
        rm2 = RoomManager()
        new_host = ClientSession(player_id="host_new", room_manager=rm2)
        new_guest = ClientSession(player_id="guest_new", room_manager=rm2)
        lobby2 = new_host.handle_message({
            "type": "create_room_from_save",
            "player_name": "新房主",
            "save_data": save_data,
        })["lobby"]
        self.assertTrue(lobby2["from_save"])
        self.assertEqual(lobby2["scenario_id"], "eastern_front")
        self.assertEqual(lobby2["save_meta"]["name"], "多人东线R1")

        # Cannot switch scenario on a save-based room.
        with self.assertRaises(ValueError):
            new_host.handle_message({"type": "set_room_scenario", "scenario_id": "global_war"})

        new_guest.handle_message({
            "type": "join_room",
            "room_id": lobby2["room_id"],
            "player_name": "新玩家",
        })
        # Swap who controls which country!
        new_host.handle_message({"type": "select_room_country", "country_id": "SOV", "claim": True})
        new_guest.handle_message({"type": "select_room_country", "country_id": "GER", "claim": True})

        started = new_host.handle_message({"type": "start_room_match"})
        self.assertEqual(started["state"]["phase"], "PLANNING")
        self.assertEqual(started["state"]["pending_turn_order_country"], "GER")
        self.assertEqual(started["state"]["countries"]["GER"]["player_id"], "guest_new")
        self.assertEqual(started["state"]["countries"]["SOV"]["player_id"], "host_new")

        # New guest (now controlling GER) can pick turn order slot.
        picked = new_guest.handle_message({
            "type": "pick_turn_order_slot",
            "country_id": "GER",
            "slot_index": 0,
        })
        self.assertEqual(picked["state"]["turn_order"][0], "GER")

    def test_cross_mode_multiplayer_save_loaded_in_solo(self) -> None:
        rm = RoomManager()
        host = ClientSession(player_id="h1", room_manager=rm)
        guest = ClientSession(player_id="g1", room_manager=rm)
        lobby = host.handle_message({"type": "create_room", "player_name": "H", "scenario_id": "eastern_front"})["lobby"]
        guest.handle_message({"type": "join_room", "room_id": lobby["room_id"], "player_name": "G"})
        host.handle_message({"type": "select_room_country", "country_id": "GER", "claim": True})
        guest.handle_message({"type": "select_room_country", "country_id": "SOV", "claim": True})
        host.handle_message({"type": "start_room_match"})
        save_data = host.handle_message({"type": "export_save", "name": "转单人"})["save_data"]

        solo = ClientSession(player_id="solo_x", room_manager=RoomManager())
        snap = solo.handle_message({"type": "start_solo_from_save", "save_data": save_data})
        self.assertFalse(snap["state"]["is_multiplayer"])
        self.assertEqual(snap["state"]["scenario_id"], "eastern_front")

    def test_invalid_save_rejected(self) -> None:
        with self.assertRaises(ValueError):
            deserialize_match_state({"format_version": 999, "state": {}})


if __name__ == "__main__":
    unittest.main()
