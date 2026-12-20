import asyncio
import base64
import hashlib
import json
import os
import struct
import unittest
from unittest.mock import patch

from server.warroom_server.game.engine import GameEngine
from server.warroom_server.game.phases import OfficerAssignments, Phase
from server.warroom_server.transport import ClientSession, read_ws_frame, start_ws_server


def _encode_client_frame(text: str) -> bytes:
    payload = text.encode("utf-8")
    header = bytearray([0x81])
    length = len(payload)
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", length))
    mask = os.urandom(4)
    header.extend(mask)
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return bytes(header) + masked


class EngineAndSessionTests(unittest.TestCase):
    def test_equal_zero_bids_draw_picker_order_once(self):
        engine = GameEngine.from_scenario(
            {"GER": "p1", "SOV": "p1"}, OfficerAssignments("p1")
        )
        engine.settle_economy("p1", expected_round=1)

        with patch("server.warroom_server.game.engine.shuffle", side_effect=list.reverse) as draw:
            engine.submit_planning("GER", 0, [])
            draw.assert_not_called()
            state = engine.submit_planning("SOV", 0, [])
            self.assertEqual(state.turn_order_picker_queue, ("SOV", "GER"))
            state = engine.pick_turn_order_slot("p1", "SOV", 1)
            self.assertEqual(state.turn_order_picker_queue, ("GER",))
            draw.assert_called_once()

    def test_engine_settles_economy_and_increments_version(self):
        engine = GameEngine.from_scenario(
            {"GER": "p1", "SOV": "ai_SOV"},
            OfficerAssignments("p1"),
        )
        self.assertEqual(engine.state.version, 1)
        self.assertEqual(engine.state.round_state.phase, Phase.ECONOMY)

        updated = engine.settle_economy("p1", expected_round=1)
        self.assertEqual(updated.version, 2)
        self.assertEqual(updated.round_state.phase, Phase.PLANNING)
        snapshot = updated.to_snapshot()
        self.assertEqual(snapshot["phase"], "PLANNING")
        self.assertEqual(snapshot["countries"]["GER"]["stockpile"], {"oil": 4, "iron": 8, "osr": 13})
        self.assertEqual(snapshot["countries"]["SOV"]["stockpile"], {"oil": 6, "iron": 6, "osr": 11})

        with self.assertRaises(ValueError):
            engine.settle_economy("p1", expected_round=1)

    def test_solo_session_for_ger_and_sov(self):
        for country_id, expected_stockpile in [
            ("GER", {"oil": 4, "iron": 8, "osr": 13}),
            ("SOV", {"oil": 6, "iron": 6, "osr": 11}),
        ]:
            with self.subTest(country_id=country_id):
                session = ClientSession()
                reply = session.handle_message({
                    "type": "start_solo",
                    "scenario_id": "eastern_front",
                    "country_id": country_id,
                })
                self.assertEqual(reply["type"], "state_snapshot")
                state = reply["state"]
                self.assertEqual(state["round_number"], 1)
                self.assertEqual(state["phase"], "PLANNING")
                self.assertEqual(state["countries"][country_id]["stockpile"], expected_stockpile)

    def test_planning_bids_order_and_transition_to_movement(self):
        session = ClientSession()
        session.handle_message({
            "type": "start_solo",
            "scenario_id": "eastern_front",
            "country_id": "GER",
        })
        # GER confirms with bid 1, then cancels, then re-confirms with bid 2
        s1 = session.handle_message({
            "type": "submit_planning",
            "country_id": "GER",
            "oil_bid": 1,
            "orders": [{"unit_id": "11", "to_tile_id": "G6"}],
        })["state"]
        self.assertIsNone(s1["pending_turn_order_country"])
        self.assertEqual(s1["confirmed_countries"], ["GER"])

        s2 = session.handle_message({"type": "cancel_planning", "country_id": "GER"})["state"]
        self.assertEqual(s2["confirmed_countries"], [])

        session.handle_message({
            "type": "submit_planning",
            "country_id": "GER",
            "oil_bid": 2,
            "orders": [{"unit_id": "11", "to_tile_id": "G6"}],
        })
        # SOV confirms with higher bid 5 -> SOV picks first!
        s3 = session.handle_message({
            "type": "submit_planning",
            "country_id": "SOV",
            "oil_bid": 5,
            "orders": [],
        })["state"]
        self.assertEqual(s3["pending_turn_order_country"], "SOV")
        self.assertEqual(s3["player_count"], 2)
        self.assertEqual(s3["turn_order"], [None, None])

        # GER cannot pick out of turn
        with self.assertRaises(ValueError):
            session.handle_message({
                "type": "pick_turn_order_slot",
                "country_id": "GER",
                "slot_index": 0,
            })

        # SOV picks slot 1 (second position), still in PLANNING waiting for GER
        s4 = session.handle_message({
            "type": "pick_turn_order_slot",
            "country_id": "SOV",
            "slot_index": 1,
        })["state"]
        self.assertEqual(s4["phase"], "PLANNING")
        self.assertEqual(s4["turn_order"], [None, "SOV"])
        self.assertEqual(s4["pending_turn_order_country"], "GER")

        # GER picks slot 0 -> Phase 2 ends and transitions to MOVEMENT!
        s5 = session.handle_message({
            "type": "pick_turn_order_slot",
            "country_id": "GER",
            "slot_index": 0,
        })["state"]
        self.assertEqual(s5["phase"], "MOVEMENT")
        self.assertEqual(s5["turn_order"], ["GER", "SOV"])
        self.assertIsNone(s5["pending_turn_order_country"])


class WebSocketServerTests(unittest.TestCase):
    def test_websocket_start_solo_roundtrip(self):
        async def _run() -> dict:
            server = await start_ws_server("127.0.0.1", 0)
            port = server.sockets[0].getsockname()[1]
            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                key = base64.b64encode(os.urandom(16)).decode("ascii")
                handshake = (
                    f"GET / HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{port}\r\n"
                    f"Upgrade: websocket\r\n"
                    f"Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Key: {key}\r\n"
                    f"Sec-WebSocket-Version: 13\r\n\r\n"
                )
                writer.write(handshake.encode("ascii"))
                await writer.drain()
                raw_response = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
                expected_accept = base64.b64encode(
                    hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
                ).decode("ascii")
                self.assertIn("101 Switching Protocols", raw_response)
                self.assertIn(expected_accept, raw_response)

                writer.write(_encode_client_frame(json.dumps({
                    "type": "start_solo",
                    "scenario_id": "eastern_front",
                    "country_id": "GER",
                })))
                await writer.drain()
                frame = await read_ws_frame(reader)
                self.assertIsNotNone(frame)
                fin, opcode, payload = frame
                self.assertTrue(fin)
                self.assertEqual(opcode, 0x1)
                writer.close()
                await writer.wait_closed()
                return json.loads(payload.decode("utf-8"))
            finally:
                server.close()
                await server.wait_closed()

        reply = asyncio.run(_run())
        self.assertEqual(reply["type"], "state_snapshot")
        self.assertEqual(reply["state"]["phase"], "PLANNING")
        self.assertEqual(reply["state"]["countries"]["GER"]["stockpile"], {"oil": 4, "iron": 8, "osr": 13})
        self.assertEqual(reply["state"]["countries"]["SOV"]["stockpile"], {"oil": 6, "iron": 6, "osr": 11})

    def test_http_health_endpoint(self):
        async def _run():
            server = await start_ws_server("127.0.0.1", 0)
            try:
                port = server.sockets[0].getsockname()[1]
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.write(b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
                await writer.drain()
                raw = await reader.read()
                writer.close()
                await writer.wait_closed()
                return raw.decode("utf-8")
            finally:
                server.close()
                await server.wait_closed()

        raw_resp = asyncio.run(_run())
        self.assertIn("200 OK", raw_resp)
        body = json.loads(raw_resp.split("\r\n\r\n", 1)[1])
        self.assertEqual(body["status"], "ok")
        self.assertIn("version", body)

    def test_ping_pong_and_reconnect_token_recovery(self):
        from server.warroom_server.transport import ClientSession, RoomManager

        class _DummyWriter:
            def __init__(self):
                self.closed = False

            def close(self):
                self.closed = True

        rm = RoomManager()
        w1 = _DummyWriter()
        w2 = _DummyWriter()
        s1 = ClientSession(player_id="p_host", room_manager=rm, writer=w1)
        s2 = ClientSession(player_id="p_guest", room_manager=rm, writer=w2)

        self.assertEqual(s1.handle_message({"type": "ping"}), {"type": "pong"})

        lobby1 = s1.handle_message({"type": "create_room", "player_name": "Host", "scenario_id": "eastern_front"})
        room_id = lobby1["lobby"]["room_id"]
        host_token = lobby1["lobby"]["reconnect_token"]
        self.assertTrue(host_token)

        lobby2 = s2.handle_message({"type": "join_room", "room_id": room_id, "player_name": "Guest"})
        guest_token = lobby2["lobby"]["reconnect_token"]
        self.assertTrue(guest_token)
        self.assertNotEqual(host_token, guest_token)

        s1.handle_message({"type": "select_room_country", "country_id": "GER"})
        s2.handle_message({"type": "select_room_country", "country_id": "SOV"})
        snap = s1.handle_message({"type": "start_room_match"})
        self.assertEqual(snap["room_id"], room_id)
        self.assertEqual(snap["reconnect_token"], host_token)

        # Spoofing without token is rejected
        attacker = ClientSession(player_id="p_evil", room_manager=rm, writer=_DummyWriter())
        with self.assertRaises(PermissionError):
            attacker.handle_message({
                "type": "join_room",
                "room_id": room_id,
                "player_id": "p_host",
                "reconnect_token": "wrong_token",
            })

        # Legitimate reconnect with token evicts stale half-open socket and restores active match
        w1_new = _DummyWriter()
        s1_reconnected = ClientSession(player_id="p_new_conn", room_manager=rm, writer=w1_new)
        re_snap = s1_reconnected.handle_message({
            "type": "join_room",
            "room_id": room_id,
            "player_id": "p_host",
            "player_name": "Host",
            "reconnect_token": host_token,
        })
        self.assertTrue(w1.closed)
        self.assertEqual(s1_reconnected.player_id, "p_host")
        self.assertEqual(re_snap["type"], "state_snapshot")
        self.assertEqual(re_snap["my_player_id"], "p_host")
        self.assertIsNotNone(s1_reconnected.active_engine)
