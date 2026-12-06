import asyncio
import base64
import hashlib
import json
import struct
from pathlib import Path

from .game.engine import GameEngine
from .game.phases import OfficerAssignments
from .scenarios import DEFAULT_SCENARIO, _read_config

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_SCENARIOS: dict[str, Path] = {
    "eastern_front": DEFAULT_SCENARIO,
}


class ClientSession:
    """Tracks one WebSocket connection and its active match engine."""

    def __init__(self, player_id: str = "local_player") -> None:
        self.player_id = player_id
        self.engine: GameEngine | None = None

    def handle_message(self, payload: dict) -> dict:
        msg_type = payload.get("type")
        if msg_type == "start_solo":
            return self._handle_start_solo(payload)
        if msg_type == "settle_economy":
            return self._handle_settle_economy(payload)
        if msg_type == "submit_planning":
            return self._handle_submit_planning(payload)
        if msg_type == "cancel_planning":
            return self._handle_cancel_planning(payload)
        if msg_type == "pick_turn_order_slot":
            return self._handle_pick_turn_order_slot(payload)
        if msg_type == "get_state":
            if self.engine is None:
                raise ValueError("No active match.")
            return {"type": "state_snapshot", "state": self.engine.state.to_snapshot()}
        raise ValueError(f"Unsupported message type: {msg_type!r}.")

    def _handle_start_solo(self, payload: dict) -> dict:
        scenario_id = payload.get("scenario_id", "eastern_front")
        scenario_path = _SCENARIOS.get(scenario_id)
        if scenario_path is None:
            raise ValueError(f"Unknown scenario {scenario_id!r}.")

        country_id = payload.get("country_id")
        scenario_data = _read_config(scenario_path)
        scenario_countries = scenario_data["countries"]
        if not isinstance(country_id, str) or country_id not in scenario_countries:
            raise ValueError(f"Unknown country {country_id!r} for scenario {scenario_id!r}.")

        players = {
            cid: self.player_id if cid == country_id else f"ai_{cid}"
            for cid in scenario_countries
        }
        officers = OfficerAssignments(scheduler=self.player_id)
        engine = GameEngine.from_scenario(players, officers, scenario_path=scenario_path)
        if payload.get("auto_settle_economy", True):
            engine.settle_economy(self.player_id, expected_round=1)
        self.engine = engine
        return {"type": "state_snapshot", "state": engine.state.to_snapshot()}

    def _handle_settle_economy(self, payload: dict) -> dict:
        if self.engine is None:
            raise ValueError("No active match.")
        expected_round = payload.get("expected_round")
        if type(expected_round) is not int:
            raise ValueError("expected_round must be an integer.")
        state = self.engine.settle_economy(self.player_id, expected_round=expected_round)
        return {"type": "state_snapshot", "state": state.to_snapshot()}

    def _handle_submit_planning(self, payload: dict) -> dict:
        if self.engine is None:
            raise ValueError("No active match.")
        country_id = payload.get("country_id")
        oil_bid = payload.get("oil_bid", 0)
        orders = payload.get("orders", [])
        if not isinstance(country_id, str) or not isinstance(orders, list):
            raise ValueError("Invalid planning payload.")
        state = self.engine.submit_planning(country_id, int(oil_bid), orders)
        return {"type": "state_snapshot", "state": state.to_snapshot()}

    def _handle_cancel_planning(self, payload: dict) -> dict:
        if self.engine is None:
            raise ValueError("No active match.")
        country_id = payload.get("country_id")
        if not isinstance(country_id, str):
            raise ValueError("Invalid country_id.")
        state = self.engine.cancel_planning(country_id)
        return {"type": "state_snapshot", "state": state.to_snapshot()}

    def _handle_pick_turn_order_slot(self, payload: dict) -> dict:
        if self.engine is None:
            raise ValueError("No active match.")
        country_id = payload.get("country_id")
        slot_index = payload.get("slot_index")
        if not isinstance(country_id, str) or type(slot_index) is not int:
            raise ValueError("Invalid turn-order pick payload.")
        state = self.engine.pick_turn_order_slot(self.player_id, country_id, slot_index)
        return {"type": "state_snapshot", "state": state.to_snapshot()}


def encode_ws_frame(opcode: int, data: bytes) -> bytes:
    header = bytearray([0x80 | (opcode & 0x0F)])
    length = len(data)
    if length < 126:
        header.append(length)
    elif length < 65536:
        header.append(126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(127)
        header.extend(struct.pack("!Q", length))
    return bytes(header) + data


async def read_ws_frame(reader: asyncio.StreamReader) -> tuple[bool, int, bytes] | None:
    try:
        first_two = await reader.readexactly(2)
    except asyncio.IncompleteReadError:
        return None

    b1, b2 = first_two
    fin = (b1 & 0x80) != 0
    opcode = b1 & 0x0F
    masked = (b2 & 0x80) != 0
    length = b2 & 0x7F
    if length == 126:
        (length,) = struct.unpack("!H", await reader.readexactly(2))
    elif length == 127:
        (length,) = struct.unpack("!Q", await reader.readexactly(8))

    mask_key = await reader.readexactly(4) if masked else b""
    payload = await reader.readexactly(length)
    if masked:
        payload = bytes(byte ^ mask_key[index % 4] for index, byte in enumerate(payload))
    return fin, opcode, payload


async def _perform_handshake(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> bool:
    raw_headers = await reader.readuntil(b"\r\n\r\n")
    lines = raw_headers.decode("latin-1").split("\r\n")
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            key, value = line.split(":", 1)
            headers[key.strip().lower()] = value.strip()

    ws_key = headers.get("sec-websocket-key")
    if not ws_key:
        writer.write(b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n")
        await writer.drain()
        return False

    accept = base64.b64encode(
        hashlib.sha1((ws_key + _WS_GUID).encode("ascii")).digest()
    ).decode("ascii")
    response = (
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
    )
    writer.write(response.encode("ascii"))
    await writer.drain()
    return True


async def _handle_client(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> None:
    session = ClientSession()
    try:
        if not await _perform_handshake(reader, writer):
            return

        fragments = bytearray()
        while True:
            opcode_info = await read_ws_frame(reader)
            if opcode_info is None:
                break
            fin, opcode, payload = opcode_info
            if opcode == 0x8:  # Close
                writer.write(encode_ws_frame(0x8, b""))
                await writer.drain()
                break
            if opcode == 0x9:  # Ping
                writer.write(encode_ws_frame(0xA, payload))
                await writer.drain()
                continue
            if opcode == 0xA:  # Pong
                continue

            if opcode in (0x1, 0x0):
                fragments.extend(payload)
                if not fin:
                    continue
                try:
                    message = json.loads(fragments.decode("utf-8"))
                    fragments.clear()
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    fragments.clear()
                    reply = {
                        "type": "error",
                        "code": "invalid_json",
                        "message": str(exc),
                    }
                    writer.write(encode_ws_frame(0x1, json.dumps(reply).encode("utf-8")))
                    await writer.drain()
                    continue

                try:
                    reply = session.handle_message(message)
                except PermissionError as exc:
                    reply = {"type": "error", "code": "permission_denied", "message": str(exc)}
                except ValueError as exc:
                    reply = {"type": "error", "code": "invalid_request", "message": str(exc)}

                writer.write(encode_ws_frame(0x1, json.dumps(reply).encode("utf-8")))
                await writer.drain()
    except (asyncio.IncompleteReadError, ConnectionResetError, BrokenPipeError):
        pass
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass


async def start_ws_server(host: str = "127.0.0.1", port: int = 8765) -> asyncio.Server:
    return await asyncio.start_server(_handle_client, host, port)
