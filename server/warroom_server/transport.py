import asyncio
import base64
from copy import copy
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import logging
import secrets
import socket
import struct
from time import monotonic, time
import weakref
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__, match_history
from .ai import access_keys, experience, llm_client
from .ai.billing import DAILY_BUDGET, Meter, rate_limiter
from .ai.decision import Decision
from .ai.io_log import DecisionLog, write_match_review, write_match_summary
from .ai.manager import advance as advance_ai
from .game.engine import GameEngine
from .game.movement import AXIS_COUNTRIES, ALLIED_COUNTRIES, PinChoiceRequired, RouteChoiceRequired
from .game.phases import OfficerAssignments, Phase
from .game.refit import deployment_excess, valid_air_landing_tiles
from .game.save_load import deserialize_match_state, remap_state_players, serialize_match_state
from .game.state import MatchState
from .human_replay import HumanWinReplay
from .scenarios import DEFAULT_SCENARIO, _read_config, get_data_dir

_RL_LABELS = {"rl_v31": "V3.1 AI", "rl_v32": "强化学习 V3.2", "rl_v33": "强化学习 V3.3"}

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_MAX_WS_PAYLOAD_BYTES = 16 * 1024 * 1024
_SCENARIO_FILES: dict[str, str] = {
    "eastern_front": "eastern_front.json",
    "war_in_europe": "war_in_europe.json",
    "war_in_the_pacific": "war_in_the_pacific.json",
    "global_war": "global_war.json",
}


def _scenario_path(scenario_id: str) -> Path:
    filename = _SCENARIO_FILES.get(scenario_id)
    if filename is None:
        return get_data_dir() / "eastern_front.json"
    return get_data_dir() / filename


def _load_saved_match(data: dict) -> tuple[MatchState, dict]:
    state, meta = deserialize_match_state(data)
    if state.scenario_id not in _SCENARIO_FILES:
        raise ValueError("存档剧本不存在。")
    scenario = _read_config(_scenario_path(state.scenario_id))
    expected = set(scenario["sea_tiles"]) | set(scenario["neutral_tiles"]) | set(scenario.get("impassable_tiles", []))
    for country in scenario["countries"].values():
        expected.update(country["controlled_tiles"])
    if set(state.countries) != set(scenario["countries"]) or set(state.tiles) != expected:
        raise ValueError("存档国家或地块清单与剧本不符。")
    return state, meta


_ALLIANCES = {"axis": AXIS_COUNTRIES, "allies": ALLIED_COUNTRIES}


@dataclass
class SurrenderVote:
    initiator: str
    approvals: set[str] = field(default_factory=set)
    vote_id: str = field(default_factory=lambda: secrets.token_hex(8))


_AI_SEMAPHORES: dict[str, tuple[asyncio.AbstractEventLoop, int, asyncio.Semaphore]] = {}
_BACKGROUND_SUMMARY_TASKS: set[asyncio.Task] = set()


def _ai_semaphore(limit: int, provider: str = "deepseek") -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    cur = _AI_SEMAPHORES.get(provider)
    if cur is None or cur[0] is not loop or cur[1] != limit:
        cur = (loop, limit, asyncio.Semaphore(limit))
        _AI_SEMAPHORES[provider] = cur
    return cur[2]


def _normalize_ip_addr(raw: str | None) -> str:
    if not isinstance(raw, str):
        return ""
    text = raw.strip()
    if text.lower().startswith("::ffff:"):
        text = text[7:]
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        return ""


def _extract_client_ip(writer: asyncio.StreamWriter, headers: dict[str, str]) -> str:
    peer = writer.get_extra_info("peername")
    peer_ip = _normalize_ip_addr(peer[0] if peer and len(peer) >= 1 else "")
    if peer_ip:
        try:
            addr = ipaddress.ip_address(peer_ip)
            trusted_proxy = addr.is_loopback or addr.is_private
        except ValueError:
            trusted_proxy = False
        if trusted_proxy:
            for header_name in ("x-real-ip", "x-forwarded-for"):
                raw_hdr = headers.get(header_name, "")
                if not raw_hdr:
                    continue
                first = raw_hdr.split(",", 1)[0].strip()
                forwarded = _normalize_ip_addr(first)
                if forwarded:
                    return forwarded
    return peer_ip


async def _run_experience_summary(
    *,
    match_id: str,
    scenario: str,
    ai_country: str,
    round_number: int,
    ai_outcome: str,
    end_reason: str,
    messages: list[dict],
    existing_ids: set[str],
    existing_tendency_ids: set[str],
    client_ip: str,
    player_name: str,
    cfg,
    write_log: bool,
) -> dict | None:
    started = monotonic()
    details: dict = {}
    usage = None
    review = None
    added_lessons: list[dict] = []
    dropped_lesson_ids: list[str] = []
    added_tendencies: list[dict] = []
    dropped_tendency_ids: list[str] = []
    player_profile_id = ""
    status = "applied"
    before_balance = None
    try:
        provider = getattr(cfg, "provider", "deepseek")
        if provider == "deepseek" and not DAILY_BUDGET.within(cfg.daily_budget):
            raise llm_client.ModelError("budget")
        if not rate_limiter(provider).within_daily(getattr(cfg, "daily_max_requests", None)):
            raise llm_client.ModelError("rate_limit")
        before_balance, available = await llm_client.balance(cfg)
        if not available:
            raise llm_client.ModelError("balance")
        try:
            async with _ai_semaphore(cfg.max_concurrent_ai, provider):
                answer, usage = await llm_client.choose(messages, cfg, details=details)
            if details.get("finish_reason") == "length":
                raise llm_client.ModelError("output_limit")
        finally:
            if before_balance is not None:
                try:
                    after_balance, _ = await llm_client.balance(cfg)
                    if after_balance is not None:
                        DAILY_BUDGET.record(max(0, before_balance - after_balance))
                except llm_client.ModelError:
                    pass
        if answer is None:
            raise ValueError("Response is not valid JSON")
        review = experience.validate_review(
            answer,
            existing_ids,
            existing_tendency_ids,
            redact_key=cfg.key,
        )
        applied = await asyncio.to_thread(
            experience.apply_review,
            match_id=match_id,
            scenario=scenario,
            country=ai_country,
            round_number=round_number,
            ai_outcome=ai_outcome,
            end_reason=end_reason,
            review=review,
            client_ip=client_ip,
            player_name=player_name,
        )
        added_lessons = applied.get("added") or []
        dropped_lesson_ids = applied.get("dropped") or []
        added_tendencies = applied.get("added_tendencies") or []
        dropped_tendency_ids = applied.get("dropped_tendencies") or []
        player_profile_id = str(applied.get("player_profile_id") or "")
        if applied.get("duplicate"):
            status = "duplicate"
        await asyncio.to_thread(match_history.attach_match_review, match_id, review)
    except asyncio.CancelledError:
        raise
    except llm_client.ModelError as exc:
        status = str(exc)
    except ValueError:
        status = "invalid_reply"
    except Exception:
        status = "unavailable"
    if write_log:
        await asyncio.to_thread(
            write_match_review,
            match_id=match_id,
            scenario=scenario,
            ai_country=ai_country,
            round_number=round_number,
            ai_outcome=ai_outcome,
            end_reason=end_reason,
            status=status,
            model=cfg.model,
            review=review,
            added_lessons=added_lessons,
            dropped_lesson_ids=dropped_lesson_ids,
            added_tendencies=added_tendencies,
            dropped_tendency_ids=dropped_tendency_ids,
            player_profile_id=player_profile_id,
            usage=usage,
            ms=round((monotonic() - started) * 1000),
            finish_reason=details.get("finish_reason"),
        )
    return review


@dataclass
class Room:
    room_id: str
    host_player_id: str
    scenario_id: str = "eastern_front"
    players: dict[str, str] = field(default_factory=dict)
    country_assignments: dict[str, str | None] = field(default_factory=dict)
    engine: GameEngine | None = None
    saved_state: MatchState | None = None
    save_meta: dict | None = None
    clients: dict[asyncio.StreamWriter, str] = field(default_factory=dict)
    reconnect_tokens: dict[str, str] = field(default_factory=dict)
    offline: set[str] = field(default_factory=set)
    surrender_votes: dict[str, SurrenderVote] = field(default_factory=dict)
    created_at: float = field(default_factory=time)
    started_at: float | None = None
    empty_since: float | None = None
    finished_at: float | None = None
    _reclaim_handle: asyncio.TimerHandle | None = field(default=None, repr=False, compare=False)
    history_recorded_match_id: str = ""
    final_report_cache: dict | None = None

    def voters(self, side: str) -> set[str]:
        return {
            pid for cid, pid in self.country_assignments.items()
            if cid in _ALLIANCES[side] and pid and not pid.startswith("ai_") and pid not in self.offline
        }

    def vote_surrender(self, side: str, pid: str, vote_id: str, approve: bool) -> None:
        voters = self.voters(side)
        if pid not in voters or self.engine is None:
            raise PermissionError("只有本阵营玩家可以参与投降表决。")
        vote = self.surrender_votes.get(side)
        if vote is None and not vote_id and approve:
            vote = SurrenderVote(pid)
            self.surrender_votes[side] = vote
        elif vote is None or vote.vote_id != vote_id:
            raise ValueError("投降表决已变更，请查看当前状态。")
        if not approve:
            del self.surrender_votes[side]
            return
        vote.approvals.add(pid)
        if voters and voters.issubset(vote.approvals):
            self.engine.surrender(side)
            self.surrender_votes.clear()

    def available_countries(self, pid: str) -> list[str]:
        return [cid for cid, owner in self.country_assignments.items()
                if owner is None or owner == pid or owner in self.offline]

    def snapshot(self, pid: str) -> dict:
        assert self.engine is not None
        view = self.engine.state.to_snapshot(viewer_player_id=pid)
        return self.with_room_info(view, pid)

    def with_room_info(self, view: dict, pid: str) -> dict:
        view["available_countries"] = self.available_countries(pid)
        view["surrender_votes"] = {}
        for side, vote in self.surrender_votes.items():
            voters = self.voters(side)
            if pid in voters and not view["game_winner"]:
                view["surrender_votes"][side] = {
                    "id": vote.vote_id, "initiator": self.players.get(vote.initiator, vote.initiator),
                    "approved": pid in vote.approvals, "count": len(vote.approvals & voters),
                    "total": len(voters),
                    "waiting": [self.players.get(p, p) for p in sorted(voters - vote.approvals)],
                }
        for country in view["countries"].values():
            country["player_name"] = self.players.get(country["player_id"], "")
        return view

    def issue_reconnect_token(self, player_id: str) -> str:
        token = self.reconnect_tokens.get(player_id)
        if not token:
            token = secrets.token_hex(16)
            self.reconnect_tokens[player_id] = token
        return token

    def reset_country_assignments(self) -> None:
        if self.saved_state is not None:
            self.country_assignments = {cid: None for cid in self.saved_state.countries}
            return
        sc_path = _scenario_path(self.scenario_id)
        sc_data = _read_config(sc_path)
        self.country_assignments = {cid: None for cid in sc_data["countries"]}

    def to_lobby_dict(self, viewer_player_id: str) -> dict:
        return {
            "room_id": self.room_id,
            "host_player_id": self.host_player_id,
            "my_player_id": viewer_player_id,
            "reconnect_token": self.issue_reconnect_token(viewer_player_id),
            "scenario_id": self.scenario_id,
            "started": self.engine is not None,
            "from_save": self.saved_state is not None,
            "save_meta": dict(self.save_meta) if self.save_meta else {},
            "players": dict(self.players),
            "country_assignments": dict(self.country_assignments),
        }


class RoomManager:
    EMPTY_LOBBY_TTL: float = 30.0
    EMPTY_PLAYING_TTL: float = 30 * 60.0
    FINISHED_ROOM_TTL: float = 10 * 60.0

    def __init__(
        self,
        *,
        empty_lobby_ttl: float = EMPTY_LOBBY_TTL,
        empty_playing_ttl: float = EMPTY_PLAYING_TTL,
        finished_room_ttl: float = FINISHED_ROOM_TTL,
    ) -> None:
        self.rooms: dict[str, Room] = {}
        self.empty_lobby_ttl = float(empty_lobby_ttl)
        self.empty_playing_ttl = float(empty_playing_ttl)
        self.finished_room_ttl = float(finished_room_ttl)

    def _cancel_reclaim_timer(self, room: Room) -> None:
        if room._reclaim_handle is not None:
            room._reclaim_handle.cancel()
            room._reclaim_handle = None

    def reclaim_room(self, room: Room) -> bool:
        self._cancel_reclaim_timer(room)
        if self.rooms.get(room.room_id) is room:
            self.rooms.pop(room.room_id, None)
            return True
        return False

    def _schedule_reclaim(self, room: Room, delay: float) -> None:
        self._cancel_reclaim_timer(room)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        def _expire() -> None:
            room._reclaim_handle = None
            self.cleanup_expired_rooms()

        room._reclaim_handle = loop.call_later(max(0.0, delay), _expire)

    def add_client(self, room: Room, writer: asyncio.StreamWriter, player_id: str) -> None:
        room.clients[writer] = player_id
        room.empty_since = None
        if room.finished_at is None and not (room.engine is not None and room.engine.state.game_winner):
            self._cancel_reclaim_timer(room)

    def mark_finished(self, room: Room, *, now: float | None = None) -> None:
        ts = time() if now is None else now
        if room.finished_at is None:
            room.finished_at = ts
        remaining = self.finished_room_ttl - (ts - room.finished_at)
        if remaining <= 0:
            self.reclaim_room(room)
        else:
            self._schedule_reclaim(room, remaining)

    def cleanup_expired_rooms(self, *, now: float | None = None) -> list[str]:
        ts = time() if now is None else now
        removed: list[str] = []
        for room in list(self.rooms.values()):
            is_finished = room.engine is not None and bool(room.engine.state.game_winner)
            if is_finished or room.finished_at is not None:
                if room.finished_at is None:
                    room.finished_at = ts
                if ts - room.finished_at >= self.finished_room_ttl:
                    if self.reclaim_room(room):
                        removed.append(room.room_id)
                continue
            if room.clients:
                room.empty_since = None
                continue
            if room.empty_since is not None:
                ttl = self.empty_lobby_ttl if room.engine is None else self.empty_playing_ttl
                if ts - room.empty_since >= ttl:
                    if self.reclaim_room(room):
                        removed.append(room.room_id)
        return removed

    def create_room(
        self,
        host_player_id: str,
        player_name: str,
        scenario_id: str = "eastern_front",
        *,
        saved_state: MatchState | None = None,
        save_meta: dict | None = None,
    ) -> Room:
        self.cleanup_expired_rooms()
        if saved_state is not None:
            scenario_id = saved_state.scenario_id
        elif scenario_id not in _SCENARIO_FILES:
            raise ValueError(f"Unknown scenario {scenario_id!r}.")
        for _ in range(32):
            code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(4))
            if code not in self.rooms:
                room = Room(
                    room_id=code,
                    host_player_id=host_player_id,
                    scenario_id=scenario_id,
                    saved_state=saved_state,
                    save_meta=dict(save_meta) if save_meta else None,
                )
                room.players[host_player_id] = player_name or host_player_id
                room.reset_country_assignments()
                self.rooms[code] = room
                return room
        raise RuntimeError("Failed to allocate room code.")

    def get_room(self, room_id: str) -> Room:
        self.cleanup_expired_rooms()
        room = self.rooms.get(room_id.strip().upper())
        if room is None:
            raise ValueError(f"Room {room_id!r} not found.")
        return room

    def remove_client(
        self,
        room: Room,
        writer: asyncio.StreamWriter,
        *,
        reconnecting: bool = False,
        now: float | None = None,
    ) -> None:
        ts = time() if now is None else now
        pid = room.clients.pop(writer, None)
        if pid is not None and pid not in room.clients.values():
            room.offline.add(pid)
        if not room.clients:
            if room.engine is None:
                if reconnecting:
                    room.empty_since = ts
                    self._schedule_reclaim(room, self.empty_lobby_ttl)
                else:
                    self.reclaim_room(room)
            else:
                if room.empty_since is None:
                    room.empty_since = ts
                if room.finished_at is not None or room.engine.state.game_winner:
                    self.mark_finished(room, now=ts)
                else:
                    self._schedule_reclaim(room, self.empty_playing_ttl)
            return
        if room.host_player_id not in room.clients.values():
            room.host_player_id = next(iter(room.clients.values()))


_GLOBAL_ROOMS = RoomManager()
_ACTIVE_SESSIONS: set["ClientSession"] = set()


class ClientSession:
    """Tracks one WebSocket connection and its active match engine or multiplayer room."""

    def __init__(
        self,
        player_id: str = "local_player",
        room_manager: RoomManager | None = None,
        writer: asyncio.StreamWriter | None = None,
        session_registry: set["ClientSession"] | None = None,
    ) -> None:
        self.player_id = player_id
        self.display_name = ""
        self.connected_at = time()
        self.engine: GameEngine | None = None
        self._solo_ai = False
        self._human_replay: HumanWinReplay | None = None
        self._human_cid = "GER"
        self._ai_cid = "SOV"
        self._client_ip = ""
        self._human_player_name = ""
        self.allow_deepseek = False
        self._authorized_ai_key = ""
        self._ai_provider = ""
        self._deepseek = False
        self.meter = Meter()
        self._ai_task: asyncio.Task | None = None
        self._ai_state: MatchState | None = None
        self._ai_tile_id: str | None = None
        self._attempted = None
        self._battle_attempts: set[tuple[int, str]] = set()
        self._prepared_stances: dict[tuple[int, str], tuple[Decision, dict]] = {}
        self._ai_memory: dict = {}
        self._summary_logged_match_id = ""
        self._summary_task: asyncio.Task | None = None
        self._ai_status = ""
        self._pending_offline_logs: list[tuple[DecisionLog, dict]] | None = None
        self._match_started_at: float | None = None
        self._history_recorded_match_id = ""
        self._final_report_cache: dict | None = None
        self.room: Room | None = None
        self._spectators: set["ClientSession"] = set()
        self._spectating_target: "ClientSession" | None = None
        self._ended_spectators_to_notify: list["ClientSession"] = []
        self._room_manager = room_manager or _GLOBAL_ROOMS
        self._sessions = session_registry if session_registry is not None else _ACTIVE_SESSIONS
        self._writer = writer

    @property
    def solo_ai(self) -> bool:
        return self.room is None and self._solo_ai

    def _rl_fallback(self) -> bool:
        return self._ai_provider in _RL_LABELS and self._ai_status == "fallback"

    def _effective_ai_mode(self) -> str:
        return "offline" if self._rl_fallback() else (self._ai_provider or "offline")

    def _offline_ai_label(self) -> str:
        if self._rl_fallback():
            return f"离线 AI（{_RL_LABELS[self._ai_provider]} 已降级）"
        return _RL_LABELS.get(self._ai_provider, "离线 AI")

    def finalize_match(self, *, reason: str = "") -> bool:
        if not self.solo_ai or self.engine is None:
            return False
        state = self.engine.state
        if state.match_id == self._summary_logged_match_id:
            return False
        if not state.game_winner:
            if reason != "player_left" or state.round_state.round_number < 3:
                return False
        if not (self.allow_deepseek and llm_client.offline_logging_enabled()):
            return False
        self._update_ai_memory(state)
        end_reason = state.game_over_reason or ("victory" if state.game_winner else reason)
        written = write_match_summary(
            state,
            human_country=self._human_cid,
            ai_country=self._ai_cid,
            ai_mode=self._effective_ai_mode(),
            end_reason=end_reason,
            ai_memory=self._ai_memory,
            usage=self.meter.summary() if (self._deepseek or self.meter.rows) else None,
            game_version=__version__,
        )
        if written:
            self._summary_logged_match_id = state.match_id
            if self._deepseek and self.allow_deepseek:
                self._schedule_experience_summary(state, end_reason=end_reason)
        return written

    def _schedule_experience_summary(self, state: MatchState, *, end_reason: str) -> asyncio.Task | None:
        provider = self._ai_provider or "deepseek"
        try:
            cfg = llm_client.load_settings(provider).for_phase("review")
        except llm_client.ModelError:
            return None
        if not cfg.auto_experience_summary:
            return None
        if provider == "deepseek":
            if cfg.budget <= 0 or self.meter.spent >= cfg.budget or not DAILY_BUDGET.within(cfg.daily_budget):
                return None
        if not rate_limiter(provider).within_daily(getattr(cfg, "daily_max_requests", None)):
            return None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return None
        ai_memory_copy = {
            k: (list(v) if isinstance(v, list) else v)
            for k, v in self._ai_memory.items()
        }
        client_ip = self._client_ip
        player_name = self._human_player_name
        log_records = experience.read_match_log_records(state.match_id)
        digest = experience.build_match_digest(
            state,
            human_country=self._human_cid,
            ai_country=self._ai_cid,
            ai_mode=provider,
            end_reason=end_reason,
            ai_memory=ai_memory_copy,
            log_records=log_records,
            client_ip=client_ip,
            player_name=player_name,
        )
        existing_ids = {
            item["id"] for item in digest.get("existing_lessons", [])
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        }
        existing_tendency_ids = {
            item["id"] for item in digest.get("existing_opponent_tendencies", [])
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        }
        messages = experience.build_review_messages(digest)
        task = loop.create_task(
            _run_experience_summary(
                match_id=state.match_id,
                scenario=state.scenario_id,
                ai_country=self._ai_cid,
                round_number=state.round_state.round_number,
                ai_outcome=digest["ai_outcome"],
                end_reason=end_reason,
                messages=messages,
                existing_ids=existing_ids,
                existing_tendency_ids=existing_tendency_ids,
                client_ip=client_ip,
                player_name=player_name,
                cfg=cfg,
                write_log=cfg.log_ai_io,
            )
        )
        _BACKGROUND_SUMMARY_TASKS.add(task)
        task.add_done_callback(_BACKGROUND_SUMMARY_TASKS.discard)
        self._summary_task = task
        return task

    def cancel_ai(self):
        if self._ai_task is not None:
            self._ai_task.cancel()
            self.meter.finish("stale")
        self._ai_task = None
        self._ai_state = None
        self._ai_tile_id = None
        self._prepared_stances.clear()

    def _ai_still_valid(self, state: MatchState, ai_state: MatchState | None, tid: str | None) -> bool:
        if ai_state is None or state.game_winner:
            return False
        if state.match_id != ai_state.match_id or state.round_state != ai_state.round_state:
            return False
        if tid is None:
            if state.round_state.phase == Phase.PLANNING:
                return self._ai_cid not in state.planning_bids and not state.turn_order_picker_queue
            if state.round_state.phase == Phase.PRODUCTION:
                return not state.production_assigning and self._ai_cid not in state.phase_confirmations
            return False
        session = state.combat_sessions.get(tid)
        if session is not None:
            return session["stage"] == "setup" and self._ai_cid not in session["confirmed_countries"]
        tile = state.tiles.get(tid)
        return tile is not None and tile.in_conflict and not tile.conflict_flipped

    @staticmethod
    def _sanitize_ai_memory(raw) -> dict:
        if not isinstance(raw, dict):
            return {}
        out: dict = {}
        raw_bids = raw.get("bids")
        if isinstance(raw_bids, list):
            bids = []
            for item in raw_bids[-6:]:
                if (isinstance(item, dict) and type(item.get("r")) is int
                        and all(isinstance(k, str) and type(v) is int for k, v in item.items())):
                    bids.append(dict(item))
            if bids:
                out["bids"] = bids
        raw_builds = raw.get("enemy_builds")
        if isinstance(raw_builds, list):
            builds = []
            for item in raw_builds[-4:]:
                units = item.get("units") if isinstance(item, dict) else None
                if (isinstance(item, dict) and type(item.get("r")) is int and isinstance(units, dict)
                        and all(isinstance(k, str) and type(v) is int and v > 0 for k, v in units.items())):
                    builds.append({"r": item["r"], "units": dict(units)})
            if builds:
                out["enemy_builds"] = builds
        for key in ("last_note", "last_reserve_reason"):
            val = raw.get(key)
            if isinstance(val, str) and val.strip():
                out[key] = val.strip()[:100]
        return out

    def _update_ai_memory(self, state: MatchState) -> None:
        if not self.solo_ai:
            return
        rd = state.round_state.round_number
        phase = state.round_state.phase
        if state.planning_bids and (phase != Phase.PLANNING or state.turn_order_picker_queue):
            bids = self._ai_memory.setdefault("bids", [])
            entry = {"r": rd, **{k: int(v) for k, v in sorted(state.planning_bids.items())}}
            if not bids or bids[-1].get("r") != rd:
                bids.append(entry)
                if len(bids) > 6:
                    del bids[:-6]
        if state.production_assigning:
            builds = self._ai_memory.setdefault("enemy_builds", [])
            counts: dict[str, int] = {}
            for troop, cnt in state.production_pool.get(self._human_cid, {}).items():
                if cnt:
                    counts[troop] = counts.get(troop, 0) + int(cnt)
            for troops in state.pending_deployments.get(self._human_cid, {}).values():
                for troop, cnt in troops.items():
                    if cnt:
                        counts[troop] = counts.get(troop, 0) + int(cnt)
            entry = {"r": rd, "units": counts}
            if not builds or builds[-1].get("r") != rd:
                builds.append(entry)
                if len(builds) > 4:
                    del builds[:-4]

    def _record_ai_decision_memory(self, state: MatchState, selected: dict | None) -> None:
        if not isinstance(selected, dict):
            return
        rd = state.round_state.round_number
        if "orders" in selected or selected.get("surrender"):
            note = selected.get("plan_note")
            if isinstance(note, str) and note.strip():
                self._ai_memory["last_note"] = f"R{rd}: {note.strip()[:80]}"
        elif "reserve_reason" in selected:
            reason = selected.get("reserve_reason")
            if isinstance(reason, str) and reason.strip():
                self._ai_memory["last_reserve_reason"] = f"R{rd}: {reason.strip()[:80]}"
            else:
                self._ai_memory.pop("last_reserve_reason", None)

    def _authorize_deepseek(self, payload: dict, *, consume: bool) -> None:
        if not access_keys.has_configured_keys():
            return
        raw_key = payload.get("ai_key")
        if not isinstance(raw_key, str) or not raw_key.strip():
            raw_key = self._authorized_ai_key
        ok, info = access_keys.verify_key(raw_key, consume=consume)
        if not ok:
            raise PermissionError(info)
        self._authorized_ai_key = str(raw_key).strip().upper()
        self.allow_deepseek = True

    def _handle_verify_ai_key(self, payload: dict) -> dict:
        required = access_keys.has_configured_keys()
        if not required:
            return {"type": "ai_key_verified", "ok": True, "required": False, "message": ""}
        ok, info = access_keys.verify_key(payload.get("ai_key"), consume=False)
        return {
            "type": "ai_key_verified",
            "ok": ok,
            "required": True,
            "message": "" if ok else info,
        }

    @staticmethod
    def _resolve_requested_provider(payload: dict, fallback: str = "") -> str:
        raw = payload.get("ai_provider")
        if isinstance(raw, str) and raw.strip():
            norm = raw.strip().lower()
            if norm in ("gemini_cli", "gemini"):
                return "gemini_cli"
            if norm == "rl":
                return "rl_v33"
            if norm == "deepseek" or norm in _RL_LABELS:
                return norm
            if norm == "offline":
                return ""
        if payload.get("deepseek") is True:
            return fallback if fallback in ("deepseek", "gemini_cli") else "deepseek"
        return ""

    def _set_ai(self, enabled=False, deepseek=False, attempted=False, meter=None,
                human_cid="GER", ai_cid="SOV", memory=None, provider: str = "", resumed=False):
        self.cancel_ai()
        self.meter = meter or Meter()
        self._solo_ai = enabled
        self._human_cid = human_cid
        self._ai_cid = ai_cid
        resolved = ""
        if enabled:
            if provider in ("deepseek", "gemini_cli") or provider in _RL_LABELS:
                resolved = provider
            elif deepseek:
                resolved = "deepseek"
        self._ai_provider = resolved
        self._human_replay = HumanWinReplay(human_cid, resolved or "offline", resumed=resumed) if enabled else None
        self._deepseek = resolved in ("deepseek", "gemini_cli")
        self._ai_status = ""
        self._battle_attempts = set()
        self._prepared_stances = {}
        self._ai_memory = self._sanitize_ai_memory(memory) if enabled else {}
        self._attempted = self.engine.state.round_state if attempted else None
        if self._deepseek:
            if not self.allow_deepseek:
                self._ai_status = "local_only"
            else:
                try:
                    loaded = llm_client.load_settings(self._ai_provider)
                    if self._ai_provider == "gemini_cli":
                        self.meter.limit = None
                        self.meter.max_requests = loaded.max_requests_per_match
                    else:
                        self.meter.limit = loaded.budget
                        self.meter.max_requests = loaded.max_requests_per_match
                    self._ai_status = "restored" if attempted else "ready"
                except llm_client.ModelError as exc:
                    self._ai_status = str(exc)

    def _advance_solo_ai(self, engine):
        if self._ai_provider == "rl_v33" and not self._rl_fallback() and not engine.state.game_winner:
            try:
                from rl.east_v33.runtime import live_player
                controller = live_player(engine.state, self._ai_cid, self._last_rl_bid(engine))
                self._ai_status = "applied"
                advance_ai(engine, self._ai_cid, on_offline=self._log_offline, controller=controller)
                return
            except Exception:
                # Resume at the current pending action. Do not replay completed moves or rolls.
                logging.getLogger(__name__).exception("V3.3 failed, continuing this match with V3.2")
                self._ai_provider = "rl_v32"
                self._ai_status = ""
        is_v32 = self._ai_provider == "rl_v32" and self._ai_status != "fallback"
        advance_ai(engine, self._ai_cid, defer=self._defer_ai, on_offline=self._log_offline,
                   apply_policy=self._apply_rl if self._ai_provider in _RL_LABELS else None,
                   tree_rebase=not self._ai_provider or self._rl_fallback(),
                   adaptive=is_v32,
                   micro_solver=is_v32,
                   movement_search=is_v32)

    def _last_rl_bid(self, engine):
        # Only bids from completed, revealed rounds may enter the model.
        rd = engine.state.round_state.round_number
        return next((entry[self._human_cid] for entry in reversed(self._ai_memory.get("bids", []))
                     if entry["r"] < rd and self._human_cid in entry), -1)

    def _apply_rl(self, engine, decision):
        if self._ai_status == "fallback":
            return None
        last_bid = self._last_rl_bid(engine)
        try:
            from rl.east_v3.inference import decide
            answer = (
                decide(decision, last_bid, v32=True, search=True, micro_solver=True)
                if self._ai_provider == "rl_v32"
                else decide(decision, last_bid)
            )
        except Exception:
            # Missing model/runtime or an invalid prediction must not strand a solo game.
            logging.getLogger(__name__).exception("RL inference failed, using the offline decision tree")
            self._ai_status = "fallback"
            return None
        try:
            selected = decision.submit(engine, answer)
        except ValueError:
            logging.getLogger(__name__).exception("RL action rejected, using the offline decision tree")
            self._ai_status = "fallback"
            return None
        self._ai_status = "applied"
        return answer, selected

    def _log_offline(self, state, cid, decision, answer, selected):
        self._record_ai_decision_memory(state, selected)
        if self.allow_deepseek and llm_client.offline_logging_enabled():
            source = self._ai_provider if self._ai_provider in _RL_LABELS and self._ai_status == "applied" else "offline"
            log = DecisionLog(state, cid, source)
            fields = dict(
                status="applied", fallback_reason=None if source in _RL_LABELS else self._ai_status or None,
                input=decision.payload(), answer=answer, selected=selected,
            )
            if self._pending_offline_logs is not None:
                self._pending_offline_logs.append((log, fields))
            else:
                log.write("decision", **fields)

    def _start_ai(self, engine, cid, tid=None):
        state = engine.state
        if tid is None:
            self._attempted = state.round_state
        else:
            self._battle_attempts.add((state.round_state.round_number, tid))
        try:
            self._update_ai_memory(state)
            lessons = experience.load_lessons(
                state.scenario_id, cid, phase=state.round_state.phase.name,
            )
            tendencies = (
                experience.load_opponent_tendencies(
                    state.scenario_id,
                    cid,
                    client_ip=self._client_ip,
                    player_name=self._human_player_name,
                )
                if tid is None
                else []
            )
            decision = Decision(
                state, cid, tid,
                memory=self._ai_memory if tid is None else None,
                experience=lessons or None,
                opponent_tendencies=tendencies or None,
            )
            battle_units = 0
            my_battle_units = None
            if tid is not None:
                summary = decision.payload().get("battle", {}).get("summary", {})
                my_battle_units = int(summary.get("my_units", 0))
                battle_units = my_battle_units + int(summary.get("enemy_units", 0))
            cfg = llm_client.load_settings(self._ai_provider or "deepseek").for_phase(
                state.round_state.phase.name, battle_units=battle_units, my_units=my_battle_units
            )
            messages = decision.messages()
        except llm_client.ModelError as exc:
            self._ai_status = str(exc)
            return False
        except (OSError, ValueError):
            self._ai_status = "unavailable"
            return False
        if not self.meter.within_budget(cfg, state, cid):
            self._ai_status = self.meter.blocked[-1]["status"] if self.meter.blocked else "budget"
            return False
        self._ai_state = state
        self._ai_tile_id = tid
        self._ai_status = "thinking"
        self._ai_task = asyncio.create_task(self._request_ai(engine, state, cid, decision, messages, cfg, tid))
        return True

    def _precompute_combat(self, engine, cid):
        if not self._deepseek or self._ai_status in ("missing_key", "disabled", "bad_config", "local_only"):
            return
        if self._ai_task is not None:
            return
        state = engine.state
        if state.round_state.phase != Phase.COMBAT or state.game_winner:
            return
        round_num = state.round_state.round_number
        open_candidates = []
        unopened_candidates = []
        for tid, tile in sorted(state.tiles.items()):
            if not tile.in_conflict or tile.conflict_flipped:
                continue
            key = (round_num, tid)
            if key in self._battle_attempts or key in self._prepared_stances:
                continue
            session = state.combat_sessions.get(tid)
            if session is not None:
                if (session["stage"] == "setup"
                        and cid in session["participants"]
                        and cid not in session["confirmed_countries"]
                        and len(session["participants"]) > 1):
                    open_candidates.append(tid)
            else:
                from .game.combat_session import open_combat_session
                preview = open_combat_session(tid, tile, state.units)
                if cid in preview["participants"] and len(preview["participants"]) > 1:
                    unopened_candidates.append(tid)
        for tid in open_candidates + unopened_candidates:
            if self._start_ai(engine, cid, tid):
                return
            if self._ai_status in ("missing_key", "disabled", "bad_config", "local_only", "budget", "rate_limit"):
                return

    def _defer_ai(self, engine, cid, tid=None):
        if not self._deepseek or self._ai_status in ("missing_key", "disabled", "bad_config", "local_only"):
            return False
        state = engine.state
        if tid is not None:
            key = (state.round_state.round_number, tid)
            confirmed = state.combat_sessions[tid]["confirmed_countries"]
            if self._human_cid not in confirmed:
                return True
            if key in self._prepared_stances:
                decision, answer = self._prepared_stances.pop(key)
                try:
                    decision.submit(engine, answer)
                    return True
                except ValueError:
                    return False
        if self._ai_task is not None:
            if self._ai_still_valid(state, self._ai_state, self._ai_tile_id):
                return True
            self.cancel_ai()
            self._ai_status = "stale"
        if tid is not None:
            if (state.round_state.round_number, tid) in self._battle_attempts:
                return False
            return self._start_ai(engine, cid, tid)
        if self._attempted == state.round_state:
            return False
        return self._start_ai(engine, cid, None)

    async def _request_ai(self, engine, state, cid, decision, messages, cfg, tid=None):
        meter = self.meter
        meter.synced = False
        current_messages = messages
        attempt_cfg = cfg
        status = "applied"
        usage = None
        for attempt in range(cfg.invalid_reply_retries + 1):
            status = "applied"
            trace = None
            details = {}
            answer = selected = usage = None
            err_msg = ""
            try:
                if attempt == 0:
                    amount, available = await llm_client.balance(cfg)
                    if self._ai_task is not asyncio.current_task() or self.engine is not engine:
                        return
                    if amount is not None:
                        meter.update_balance(amount)
                    if not available:
                        raise llm_client.ModelError("balance")
                if not meter.within_budget(cfg, state, cid):
                    raise llm_client.ModelError(
                        "rate_limit"
                        if not rate_limiter(getattr(cfg, "provider", "deepseek")).within_daily(getattr(cfg, "daily_max_requests", None))
                        else "budget"
                    )
                if not self._ai_still_valid(engine.state, state, tid):
                    raise llm_client.ModelError("stale")
                meter.begin(cfg, state, cid)
                try:
                    if attempt_cfg.log_ai_io:
                        trace = DecisionLog(state, cid, getattr(attempt_cfg, "provider", "deepseek"))
                        await trace.write_async(
                            "input", model=attempt_cfg.model, messages=current_messages, thinking=attempt_cfg.thinking,
                            max_tokens=attempt_cfg.output_limit, reasoning_effort=attempt_cfg.reasoning_effort,
                        )
                    async with _ai_semaphore(attempt_cfg.max_concurrent_ai, getattr(attempt_cfg, "provider", "deepseek")):
                        answer, usage = await llm_client.choose(current_messages, attempt_cfg, details=details)
                    if details.get("finish_reason") == "length":
                        raise llm_client.ModelError("output_limit")
                finally:
                    if self._ai_task is asyncio.current_task() and getattr(cfg, "provider", "deepseek") != "gemini_cli":
                        try:
                            amount, _ = await llm_client.balance(cfg)
                            if amount is not None:
                                meter.update_balance(amount)
                        except llm_client.ModelError:
                            # A paid decision remains usable. Reconcile before the next call.
                            meter.synced = False
                if self._ai_task is not asyncio.current_task() or self.engine is not engine:
                    return
                if self._ai_still_valid(engine.state, state, tid):
                    if answer is None:
                        raise ValueError("Response is not valid JSON")
                    if tid is not None:
                        session = engine.state.combat_sessions.get(tid)
                        if session is not None and self._human_cid in session["confirmed_countries"]:
                            selected = decision.submit(engine, answer)
                        else:
                            selected = decision.validate(answer)
                            self._prepared_stances[(state.round_state.round_number, tid)] = (decision, answer)
                    else:
                        selected = decision.submit(engine, answer)
                        self._record_ai_decision_memory(state, selected)
                else:
                    status = "stale"
            except llm_client.ModelError as exc:
                status = str(exc)
            except (ValueError, PermissionError) as exc:
                status = "invalid_reply"
                err_msg = str(exc)
            except Exception:
                # No exception text, raw responses or authorization headers go to the UI.
                status = "unavailable"
            finally:
                if trace:
                    current = self._ai_task is asyncio.current_task() and self.engine is engine
                    await trace.result_async(status if current else "stale", details, answer, usage, selected, cfg.key)
            if self._ai_task is not asyncio.current_task() or self.engine is not engine:
                return
            self.meter.finish(status, usage)
            if (status == "output_limit"
                    and attempt_cfg.thinking == "enabled"
                    and attempt_cfg.reasoning_effort in ("high", "max")
                    and attempt < cfg.invalid_reply_retries
                    and self._ai_still_valid(engine.state, state, tid)
                    and meter.spent < cfg.budget
                    and DAILY_BUDGET.within(cfg.daily_budget)):
                attempt_cfg = copy(attempt_cfg)
                attempt_cfg.reasoning_effort = "low"
                current_messages = [
                    *messages,
                    {"role": "user", "content": "上次思考超长导致输出被截断。请大幅精简推演步骤，直接输出最终合法 JSON。"},
                ]
                continue
            if (status == "invalid_reply"
                    and attempt < cfg.invalid_reply_retries
                    and self._ai_still_valid(engine.state, state, tid)
                    and (getattr(cfg, "max_requests_per_match", None) is None or len(meter.rows) < cfg.max_requests_per_match)
                    and (getattr(cfg, "provider", "deepseek") == "gemini_cli" or (meter.spent < cfg.budget and DAILY_BUDGET.within(cfg.daily_budget)))
                    and rate_limiter(getattr(cfg, "provider", "deepseek")).within_daily(getattr(cfg, "daily_max_requests", None))):
                raw_prev = details.get("content")
                if raw_prev is None and answer is not None:
                    raw_prev = json.dumps(answer, ensure_ascii=False)
                feedback = err_msg or "格式或规则校验失败"
                current_messages = [
                    *messages,
                    {"role": "assistant", "content": raw_prev or "{}"},
                    {"role": "user", "content": f"上次回复未通过校验：{feedback}。请修正该问题并只返回合法 JSON。"},
                ]
                continue
            break
        self._ai_status = status
        self._ai_task = None
        self._ai_state = None
        self._ai_tile_id = None
        pending_logs: list[tuple[DecisionLog, dict]] = []
        self._pending_offline_logs = pending_logs
        try:
            # If submission failed, _attempted forces the normal offline strategy.
            reply = self._snapshot_reply()
            self._observe_replay({}, reply)
        finally:
            self._pending_offline_logs = None
        for log, fields in pending_logs:
            await log.write_async("decision", **fields)
        if self._writer is not None and not self._writer.is_closing():
            try:
                await _send_ws_json(self._writer, reply)
            except OSError:
                pass
        if self._spectators:
            await _broadcast_spectators(self, "state_snapshot")

    @property
    def active_engine(self) -> GameEngine | None:
        if self.room is not None:
            return self.room.engine
        return self.engine

    def _require_engine(self) -> GameEngine:
        eng = self.active_engine
        if eng is None:
            raise ValueError("No active match.")
        return eng

    def _require_country_owner(self, country_id: str) -> GameEngine:
        eng = self._require_engine()
        if self.room is not None or self.solo_ai:
            country = eng.state.countries.get(country_id)
            if country is None:
                raise ValueError(f"Unknown country {country_id!r}.")
            if country.player_id != self.player_id:
                raise PermissionError(f"Player {self.player_id!r} does not control {country_id!r}.")
        return eng

    def _advance_actor(self, eng: GameEngine) -> str:
        if self.room is not None:
            return eng.state.round_state.officers.scheduler
        return self.player_id

    def _require_room_host_if_multiplayer(self) -> None:
        if self.solo_ai:
            raise PermissionError("AI 对局请以本国身份操作。")
        if self.room is not None and self.player_id != self.room.host_player_id:
            raise PermissionError("Only the room host can perform this action.")

    def _require_room_host_or_actor(self, eng: GameEngine) -> GameEngine:
        if self.room is not None:
            is_host = self.player_id == self.room.host_player_id
            owns_country = any(c.player_id == self.player_id for c in eng.state.countries.values())
            if not is_host and not owns_country:
                raise PermissionError("Only an active match participant or room host can perform this action.")
        return eng

    def _require_combat_tile_participant(self, eng: GameEngine, tile_id: str) -> None:
        if self.room is None:
            return
        if self.player_id == self.room.host_player_id:
            return
        sess = eng.state.combat_sessions.get(tile_id)
        if sess is not None:
            for cid in sess.get("participants", ()):
                c = eng.state.countries.get(cid)
                if c is not None and c.player_id == self.player_id:
                    return
        for c in eng.state.countries.values():
            if tile_id in c.tile_ids and c.player_id == self.player_id:
                return
        for (uc, _), u in eng.state.units.items():
            if u.tile_id == tile_id and sum(u.strength.values()) > 0:
                c_obj = eng.state.countries.get(uc)
                if c_obj is not None and c_obj.player_id == self.player_id:
                    return
        raise PermissionError(f"Player {self.player_id!r} is not participating in combat on {tile_id!r}.")

    def _stop_spectating(self) -> None:
        if self._spectating_target is not None:
            self._spectating_target._spectators.discard(self)
            self._spectating_target = None

    def _detach_spectators(self, *, notify: bool = True) -> list["ClientSession"]:
        detached = list(self._spectators)
        self._spectators.clear()
        for spec in detached:
            if spec._spectating_target is self:
                spec._spectating_target = None
        if notify and detached:
            self._ended_spectators_to_notify.extend(detached)
        return detached

    def _ai_display_label(self) -> str:
        if self._ai_provider == "gemini_cli":
            return "Gemini AI"
        if self._deepseek:
            return "DeepSeek AI"
        return self._offline_ai_label()

    def _spectator_snapshot_reply(self, target: "ClientSession") -> dict:
        eng = target.engine
        if eng is None:
            raise ValueError("该 AI 对局已结束或不存在。")
        state = eng.state.to_snapshot(viewer_player_id=self.player_id)
        human_label = target._human_player_name or target.display_name or "玩家"
        ai_label = target._ai_display_label()
        for cid, country in state.get("countries", {}).items():
            if cid == target._ai_cid:
                country["player_name"] = ai_label
            elif cid == target._human_cid:
                country["player_name"] = human_label
        state["spectating"] = True
        state["available_countries"] = []
        state["surrender_votes"] = {}
        state["match_id"] = eng.state.match_id
        if eng.state.game_winner and target._final_report_cache is not None:
            state["final_report"] = dict(target._final_report_cache)
        return {
            "type": "state_snapshot",
            "state": state,
            "is_room_host": False,
            "my_player_id": self.player_id,
        }

    def _leave_current_room(self, *, reconnecting: bool = False) -> Room | None:
        room = self.room
        if room is None:
            return None
        if self._writer is not None:
            self._room_manager.remove_client(room, self._writer, reconnecting=reconnecting)
        elif room.host_player_id == self.player_id and room.clients:
            room.host_player_id = next(iter(room.clients.values()))
        still_connected = self.player_id in room.clients.values()
        if not still_connected:
            room.offline.add(self.player_id)
            for cid, pid in room.country_assignments.items():
                if pid == self.player_id:
                    for side, ids in _ALLIANCES.items():
                        if cid in ids:
                            room.surrender_votes.pop(side, None)
        if room.engine is None and not still_connected:
            room.players.pop(self.player_id, None)
            for cid, pid in list(room.country_assignments.items()):
                if pid == self.player_id:
                    room.country_assignments[cid] = None
        if self.player_id == room.host_player_id and room.clients and not still_connected:
            room.host_player_id = next(iter(room.clients.values()))
        self.room = None
        return room

    def _combat_session_update_reply(self, tile_id: str) -> dict:
        eng = self._require_engine()
        sess = eng.state.combat_sessions.get(tile_id)
        return {
            "type": "combat_session_update",
            "tile_id": tile_id,
            "version": eng.state.version,
            "session": eng.state.combat_snapshot(sess) if isinstance(sess, dict) else sess,
        }

    def _combat_session_reply(self, tile_id: str, *, allow_incremental: bool = False) -> dict:
        eng = self._require_engine()
        if self.solo_ai and self._deepseek:
            if allow_incremental:
                self._advance_solo_ai(eng)
                sess = eng.state.combat_sessions.get(tile_id)
                if (isinstance(sess, dict)
                        and sess.get("stage") in ("air", "surface")
                        and not eng.state.game_winner
                        and self._ai_task is None):
                    return self._combat_session_update_reply(tile_id)
            return self._snapshot_reply()
        if self.solo_ai:
            self._advance_solo_ai(eng)
            if tile_id not in eng.state.combat_sessions:
                return self._snapshot_reply()
        return self._combat_session_update_reply(tile_id)

    def _production_assignment_reply(self) -> dict:
        eng = self._require_engine()
        st = eng.state
        if self.solo_ai:
            self._update_ai_memory(st)
        return {
            "type": "production_assignment_update",
            "version": st.version,
            "production_pool": {cid: dict(p_d) for cid, p_d in st.production_pool.items()},
            "pending_deployments": {
                cid: {tid: dict(u_d) for tid, u_d in t_map.items()}
                for cid, t_map in st.pending_deployments.items()
            },
            "mobilized_infantry": {
                tid: st.units["CHN", uid].strength["inf"]
                for tid, uid in st.mobilized_infantry.items()
            },
            "phase_confirmations": list(st.phase_confirmations),
        }

    def _units_update_reply(self) -> dict:
        eng = self._require_engine()
        st = eng.state
        reply: dict = {
            "type": "units_update",
            "version": st.version,
            "command_tokens": {cid: st.command_tokens_for(cid) for cid in st.countries},
            "units": {
                f"{country_id}:{unit_id}": {
                    "country_id": country_id,
                    "id": unit.id,
                    "tile_id": unit.tile_id,
                    "unit_type": unit.unit_type.value,
                    "strength": dict(unit.strength),
                    "used": unit.used,
                    "is_carrier_air": unit.is_carrier_air,
                }
                for (country_id, unit_id), unit in st.units.items()
            },
            "pending_deployments": {
                cid: {tid: dict(u_d) for tid, u_d in t_map.items()}
                for cid, t_map in st.pending_deployments.items()
            },
            "deployment_excess": {
                cid: {
                    tid: excess
                    for tid, troops in sites.items()
                    if (excess := deployment_excess(st.tiles.get(tid), troops))
                }
                for cid, sites in st.pending_deployments.items()
            },
        }
        if st.round_state.phase == Phase.REFIT_DEPLOY:
            reply["refit_pending_air"] = [
                {
                    "country_id": cid,
                    "unit_id": uid,
                    "tile_id": u.tile_id,
                    "valid_tiles": valid_air_landing_tiles(
                        u, cid, st.countries, st.tiles, st.units, pact_active=st.pact_active
                    ),
                }
                for (cid, uid), u in st.units.items()
                if u.unit_type.value == "air_force"
                and not u.is_carrier_air
                and u.used
                and sum(u.strength.values()) > 0
            ]
        return reply

    def _record_finished_match_if_needed(self, eng: GameEngine) -> dict | None:
        state = eng.state
        if not state.game_winner:
            return None
        if self.room is not None:
            room = self.room
            self._room_manager.mark_finished(room)
            if room.history_recorded_match_id == state.match_id and room.final_report_cache is not None:
                return dict(room.final_report_cache)
            players_by_country: dict[str, dict] = {}
            for cid, country in state.countries.items():
                is_ai = country.player_id.startswith("ai_")
                pname = room.players.get(country.player_id, "") if not is_ai else ""
                players_by_country[cid] = {
                    "player_name": pname or ("AI" if is_ai else country.player_id),
                    "is_ai": is_ai,
                }
            report = match_history.build_match_report(
                state,
                mode="multiplayer",
                players_by_country=players_by_country,
                ai_mode="",
                started_at=room.started_at,
                game_version=__version__,
            )
            match_history.record_finished_match(report)
            room.history_recorded_match_id = state.match_id
            room.final_report_cache = report
            return dict(report)

        if self._history_recorded_match_id == state.match_id and self._final_report_cache is not None:
            return dict(self._final_report_cache)
        if self.solo_ai:
            if self._ai_provider == "gemini_cli":
                ai_mode = "gemini_cli"
                mode = "solo_gemini"
                ai_label = "Gemini AI"
            elif self._deepseek:
                ai_mode = "deepseek"
                mode = "solo_deepseek"
                ai_label = "DeepSeek AI"
            else:
                ai_mode = self._effective_ai_mode()
                mode = "solo_offline"
                ai_label = self._offline_ai_label()
            human_label = self._human_player_name or self.display_name or "玩家"
            players_by_country = {}
            for cid in state.countries:
                if cid == self._ai_cid:
                    players_by_country[cid] = {"player_name": ai_label, "is_ai": True}
                else:
                    players_by_country[cid] = {"player_name": human_label, "is_ai": False}
            usage = self.meter.summary() if (self._deepseek or self.meter.rows) else None
        else:
            ai_mode = ""
            mode = "solo_sandbox"
            human_label = self._human_player_name or self.display_name or "玩家"
            players_by_country = {
                cid: {"player_name": human_label, "is_ai": False}
                for cid in state.countries
            }
            usage = None
        report = match_history.build_match_report(
            state,
            mode=mode,
            players_by_country=players_by_country,
            ai_mode=ai_mode,
            started_at=self._match_started_at,
            usage=usage,
            game_version=__version__,
        )
        match_history.record_finished_match(report)
        self._history_recorded_match_id = state.match_id
        self._final_report_cache = report
        return dict(report)

    def _snapshot_reply(self) -> dict:
        eng = self._require_engine()
        if self.solo_ai:
            self._update_ai_memory(eng.state)
            if eng.state.game_winner:
                self.cancel_ai()
                self.finalize_match()
            self._advance_solo_ai(eng)
            self._update_ai_memory(eng.state)
            if eng.state.game_winner:
                self.finalize_match()
            self._precompute_combat(eng, self._ai_cid)
            final_report = self._record_finished_match_if_needed(eng)
            state = eng.state.to_snapshot(viewer_player_id=self.player_id)
            state.update(solo_ai=True, selected_country_id=self._human_cid, ai_country_id=self._ai_cid)
            if self._deepseek:
                state["deepseek_status"] = self._ai_status
                state["deepseek_usage"] = self.meter.summary()
                state["ai_provider"] = self._ai_provider or "deepseek"
            elif self._ai_provider in _RL_LABELS:
                state["ai_provider"] = self._ai_provider
                state["rl_status"] = self._ai_status or "ready"
            else:
                state["ai_provider"] = "offline"
            if final_report is not None:
                state["final_report"] = final_report
            return {"type": "state_snapshot", "state": state, "is_room_host": True}
        final_report = self._record_finished_match_if_needed(eng)
        viewer = self.player_id if self.room is not None else None
        snap = self.room.snapshot(self.player_id) if self.room else eng.state.to_snapshot()
        if final_report is not None:
            snap["final_report"] = final_report
        reply: dict = {
            "type": "state_snapshot",
            "state": snap,
            "is_room_host": (self.room is None or self.player_id == self.room.host_player_id),
        }
        if viewer is not None:
            reply["my_player_id"] = viewer
            if self.room is not None:
                reply["room_id"] = self.room.room_id
                reply["reconnect_token"] = self.room.issue_reconnect_token(viewer)
        return reply

    def handle_message(self, payload: dict) -> dict:
        reply = self._dispatch_message(payload)
        self._observe_replay(payload, reply)
        return reply

    def _observe_replay(self, payload, reply):
        if self._human_replay is None or not self.solo_ai or self.engine is None:
            return
        if reply.get("type") not in ("state_snapshot", "units_update", "combat_session_update",
                                      "production_assignment_update"):
            return
        state = self.engine.state
        try:
            # Incremental replies omit most of the board. Reconstruct the same
            # player-visible view, without touching or exposing the private log.
            view = reply.get("state") or state.to_snapshot(viewer_player_id=self.player_id)
            self._human_replay.observe(state, view, payload, self._effective_ai_mode())
        except Exception:
            logging.getLogger(__name__).exception("Could not record solo replay")
            self._human_replay = None
        if state.game_winner:
            self._human_replay = None

    def _dispatch_message(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise ValueError("Message payload must be a JSON object.")
        msg_type = payload.get("type")
        if self.solo_ai and msg_type in {
            "resolve_movement", "append_battle_report", "deduct_country_resources",
        }:
            raise PermissionError("AI 对局不允许手动修改结算。")
        if msg_type == "ping":
            return {"type": "pong"}
        if msg_type == "register_hall":
            return self._handle_register_hall(payload)
        if msg_type == "get_hall_state":
            return self._handle_get_hall_state(payload)
        if msg_type == "get_match_report":
            return self._handle_get_match_report(payload)
        if msg_type == "verify_ai_key":
            return self._handle_verify_ai_key(payload)
        if msg_type == "create_room":
            return self._handle_create_room(payload)
        if msg_type == "create_room_from_save":
            return self._handle_create_room(payload)
        if msg_type == "join_room":
            return self._handle_join_room(payload)
        if msg_type == "leave_room":
            return self._handle_leave_room()
        if msg_type == "spectate_match":
            return self._handle_spectate_match(payload)
        if msg_type == "leave_spectate":
            return self._handle_leave_spectate()
        if msg_type == "set_room_scenario":
            return self._handle_set_room_scenario(payload)
        if msg_type == "select_room_country":
            return self._handle_select_room_country(payload)
        if msg_type == "start_room_match":
            return self._handle_start_room_match(payload)
        if msg_type == "get_lobby_state":
            if self.room is None:
                raise ValueError("Not in a room.")
            return {"type": "lobby_state", "lobby": self.room.to_lobby_dict(self.player_id)}
        if msg_type == "start_solo":
            return self._handle_start_solo(payload)
        if msg_type == "start_solo_from_save":
            return self._handle_start_solo_from_save(payload)
        if msg_type == "export_save":
            return self._handle_export_save(payload)
        if msg_type == "get_state":
            if self._spectating_target is not None:
                return self._spectator_snapshot_reply(self._spectating_target)
            return self._snapshot_reply()
        if self._spectating_target is not None:
            raise PermissionError("观战模式无法执行对局操作。")
        if self.active_engine is not None and self.active_engine.state.game_winner:
            raise ValueError("对局已结束。")
        if self.active_engine is not None and self.active_engine.state.neutral_choice:
            if msg_type != "choose_neutral_defender":
                raise ValueError("请等待防守方选择中立国指挥国家。")
            actor = self.active_engine.state.neutral_choice["actor"]
            eng = self._require_country_owner(actor)
            if payload.get("version") != eng.state.version:
                raise ValueError("中立国指挥选择已过期。")
            eng.choose_neutral_defender(self._advance_actor(eng), actor, payload.get("defender"))
            return self._snapshot_reply()
        if msg_type == "vote_surrender":
            cid = payload.get("country_id")
            vote_id = payload.get("vote_id", "")
            approve = payload.get("approve")
            if not isinstance(cid, str) or not isinstance(vote_id, str) or type(approve) is not bool:
                raise ValueError("投降表决参数无效。")
            eng = self._require_country_owner(cid)
            side = next((s for s, ids in _ALLIANCES.items() if cid in ids), None)
            if side is None or cid not in eng.state.countries:
                raise ValueError("国家不在当前对局中。")
            if self.room is not None:
                self.room.vote_surrender(side, self.player_id, vote_id, approve)
            elif approve and not vote_id:
                eng.surrender(side)
            else:
                raise ValueError("没有进行中的投降表决。")
            return self._snapshot_reply()
        if msg_type == "settle_economy":
            return self._handle_settle_economy(payload)
        if msg_type == "submit_planning":
            return self._handle_submit_planning(payload)
        if msg_type == "cancel_planning":
            return self._handle_cancel_planning(payload)
        if msg_type == "pick_turn_order_slot":
            return self._handle_pick_turn_order_slot(payload)
        if msg_type == "resolve_movement":
            return self._handle_resolve_movement(payload)
        if msg_type == "execute_movement_order":
            return self._handle_execute_movement_order(payload)
        if msg_type == "skip_movement_order":
            return self._handle_skip_movement_order(payload)
        if msg_type == "dispatch_carrier_aircraft":
            return self._handle_dispatch_carrier_aircraft(payload)
        if msg_type == "finish_carrier_phase":
            return self._handle_finish_carrier_phase(payload)
        if msg_type == "deduct_country_resources":
            return self._handle_deduct_country_resources(payload)
        if msg_type == "destroy_tile_infrastructure":
            return self._handle_destroy_tile_infrastructure(payload)
        if msg_type == "destroy_pending_deployment":
            return self._handle_destroy_pending_deployment(payload)
        if msg_type == "resolve_tile_battle":
            return self._handle_resolve_tile_battle(payload)
        if msg_type == "finish_combat_phase":
            return self._handle_finish_combat_phase(payload)
        if msg_type == "append_battle_report":
            return self._handle_append_battle_report(payload)
        if msg_type == "execute_sea_raid":
            return self._handle_execute_sea_raid(payload)
        if msg_type == "undo_air_action":
            cid, uid = payload.get("country_id"), payload.get("unit_id")
            if not isinstance(cid, str) or not isinstance(uid, str):
                raise ValueError("Invalid undo_air_action payload.")
            self._require_country_owner(cid).undo_air_action(cid, uid)
            return self._snapshot_reply()
        if msg_type == "land_air_unit":
            return self._handle_land_air_unit(payload)
        if msg_type == "merge_units":
            return self._handle_merge_units(payload)
        if msg_type == "split_unit":
            return self._handle_split_unit(payload)
        if msg_type == "finish_refit_phase":
            return self._handle_finish_refit_phase(payload)
        if msg_type == "resolve_morale":
            return self._handle_resolve_morale(payload)
        if msg_type == "spend_medal_reduce_stress":
            return self._handle_spend_medal_reduce_stress(payload)
        if msg_type == "spend_medals_reduce_status":
            return self._handle_spend_medals_reduce_status(payload)
        if msg_type == "discard_morale_resources":
            return self._handle_discard_morale_resources(payload)
        if msg_type == "desert_morale_troop":
            return self._handle_desert_morale_troop(payload)
        if msg_type == "finish_morale_penalties":
            return self._handle_finish_morale_penalties(payload)
        if msg_type == "submit_production":
            return self._handle_submit_production(payload)
        if msg_type == "cancel_production":
            return self._handle_cancel_production(payload)
        if msg_type == "execute_trade":
            return self._handle_execute_trade(payload)
        if msg_type == "assign_production_unit":
            return self._handle_assign_production_unit(payload)
        if msg_type == "unassign_production_unit":
            return self._handle_unassign_production_unit(payload)
        if msg_type == "discard_production_unit":
            return self._handle_discard_production_unit(payload)
        if msg_type == "finish_production_assignment":
            return self._handle_finish_production_assignment(payload)
        if msg_type == "deploy_create_unit":
            return self._handle_deploy_create_unit(payload)
        if msg_type == "deploy_add_to_unit":
            return self._handle_deploy_add_to_unit(payload)
        if msg_type == "break_soviet_japanese_pact":
            return self._handle_break_soviet_japanese_pact(payload)
        if msg_type == "combat_open_session":
            return self._handle_combat_open_session(payload)
        if msg_type == "combat_set_stance":
            return self._handle_combat_set_stance(payload)
        if msg_type == "combat_confirm":
            return self._handle_combat_confirm(payload)
        if msg_type == "combat_roll_or_advance":
            return self._handle_combat_roll_or_advance(payload)
        if msg_type == "combat_assign_hit":
            return self._handle_combat_assign_hit(payload)
        if msg_type == "combat_decline_escort":
            return self._handle_combat_decline_escort(payload)
        if msg_type in ("combat_assign_bombing_black", "combat_assign_bombing_die"):
            return self._handle_combat_assign_bombing_die(payload)
        if msg_type == "combat_repair_unit":
            return self._handle_combat_repair_unit(payload)
        if msg_type == "combat_retreat_sub":
            return self._handle_combat_retreat_sub(payload)
        if msg_type == "combat_finalize":
            return self._handle_combat_finalize(payload)
        raise ValueError(f"Unsupported message type: {msg_type!r}.")

    def _session_presence(self, sess: "ClientSession") -> dict:
        if sess.room is not None:
            room = sess.room
            pname = room.players.get(sess.player_id) or sess.display_name or sess.player_id
            owned = [cid for cid, pid in room.country_assignments.items() if pid == sess.player_id]
            if room.engine is not None and not room.engine.state.game_winner:
                st = room.engine.state
                return {
                    "player_id": sess.player_id,
                    "player_name": pname,
                    "activity": "multiplayer",
                    "scenario_id": st.scenario_id,
                    "room_id": room.room_id,
                    "countries": owned,
                    "round_number": st.round_state.round_number,
                    "phase": st.round_state.phase.name,
                    "is_self": sess is self,
                }
            return {
                "player_id": sess.player_id,
                "player_name": pname,
                "activity": "room_waiting",
                "scenario_id": room.scenario_id,
                "room_id": room.room_id,
                "countries": owned,
                "round_number": 0,
                "phase": "",
                "is_self": sess is self,
            }
        if sess.engine is not None and not sess.engine.state.game_winner:
            st = sess.engine.state
            pname = sess._human_player_name or sess.display_name or "玩家"
            if sess.solo_ai:
                act = (
                    "solo_gemini" if sess._ai_provider == "gemini_cli"
                    else ("solo_deepseek" if sess._deepseek else "solo_offline")
                )
                countries = [sess._human_cid]
            else:
                act = "solo_sandbox"
                countries = []
            return {
                "player_id": sess.player_id,
                "player_name": pname,
                "activity": act,
                "scenario_id": st.scenario_id,
                "room_id": "",
                "countries": countries,
                "round_number": st.round_state.round_number,
                "phase": st.round_state.phase.name,
                "is_self": sess is self,
            }
        if sess._spectating_target is not None and sess._spectating_target.engine is not None:
            st = sess._spectating_target.engine.state
            return {
                "player_id": sess.player_id,
                "player_name": sess.display_name or sess._human_player_name or "观众",
                "activity": "spectating",
                "scenario_id": st.scenario_id,
                "room_id": "",
                "countries": [],
                "round_number": st.round_state.round_number,
                "phase": st.round_state.phase.name,
                "is_self": sess is self,
            }
        return {
            "player_id": sess.player_id,
            "player_name": sess.display_name or sess._human_player_name or "游客",
            "activity": "hall",
            "scenario_id": "",
            "room_id": "",
            "countries": [],
            "round_number": 0,
            "phase": "",
            "is_self": sess is self,
        }

    def _build_hall_state(self) -> dict:
        self._room_manager.cleanup_expired_rooms()
        now_ts = time()
        sessions = list(self._sessions)
        if self not in sessions:
            sessions.append(self)

        online_players = [self._session_presence(s) for s in sessions]
        order_map = {
            "multiplayer": 0,
            "room_waiting": 1,
            "solo_deepseek": 2,
            "solo_gemini": 2,
            "solo_offline": 3,
            "solo_sandbox": 4,
            "spectating": 5,
            "hall": 6,
        }
        online_players.sort(
            key=lambda item: (
                0 if item.get("is_self") else 1,
                order_map.get(str(item.get("activity")), 9),
                str(item.get("player_name", "")).lower(),
            )
        )

        active_matches: list[dict] = []
        # 1. Multiplayer rooms (waiting or playing).
        for room in list(self._room_manager.rooms.values()):
            if room.engine is not None and room.engine.state.game_winner:
                continue
            is_playing = room.engine is not None
            players_info: list[dict] = []
            for pid, pname in room.players.items():
                if pid in room.offline and not is_playing:
                    continue
                owned = [cid for cid, owner in room.country_assignments.items() if owner == pid]
                players_info.append({
                    "player_name": pname,
                    "countries": owned,
                    "is_host": pid == room.host_player_id,
                    "offline": pid in room.offline,
                })
            ref_ts = room.started_at if (is_playing and room.started_at) else room.created_at
            active_matches.append({
                "kind": "multiplayer_room",
                "room_id": room.room_id,
                "status": "playing" if is_playing else "waiting",
                "mode": "multiplayer",
                "scenario_id": room.engine.state.scenario_id if is_playing else room.scenario_id,
                "round_number": room.engine.state.round_state.round_number if is_playing else 0,
                "phase": room.engine.state.round_state.phase.name if is_playing else "",
                "player_count": len([p for p in players_info if not p["offline"]]),
                "max_players": len(room.country_assignments),
                "players": players_info,
                "from_save": room.saved_state is not None,
                "can_join": not is_playing,
                "duration_sec": max(0, int(round(now_ts - ref_ts))),
            })

        # 2. Active solo matches.
        for s in sessions:
            if s.room is not None or s.engine is None or s.engine.state.game_winner:
                continue
            st = s.engine.state
            pname = s._human_player_name or s.display_name or "玩家"
            if s.solo_ai:
                if s._ai_provider == "gemini_cli":
                    mode = "solo_gemini"
                    ai_label = "Gemini AI"
                elif s._deepseek:
                    mode = "solo_deepseek"
                    ai_label = "DeepSeek AI"
                else:
                    mode = "solo_offline"
                    ai_label = s._offline_ai_label()
                players_info = [
                    {"player_name": pname, "countries": [s._human_cid], "is_host": True, "offline": False},
                    {"player_name": ai_label, "countries": [s._ai_cid], "is_host": False, "offline": False, "is_ai": True},
                ]
            else:
                mode = "solo_sandbox"
                players_info = [
                    {"player_name": pname, "countries": list(st.countries.keys()), "is_host": True, "offline": False},
                ]
            ref_ts = s._match_started_at or s.connected_at
            active_matches.append({
                "kind": "solo_match",
                "match_id": st.match_id,
                "room_id": "",
                "status": "playing",
                "mode": mode,
                "scenario_id": st.scenario_id,
                "round_number": st.round_state.round_number,
                "phase": st.round_state.phase.name,
                "player_count": 1,
                "max_players": 1,
                "players": players_info,
                "from_save": False,
                "can_join": False,
                "can_spectate": bool(s.solo_ai),
                "spectator_count": len(s._spectators),
                "duration_sec": max(0, int(round(now_ts - ref_ts))),
            })

        active_matches.sort(
            key=lambda m: (
                0 if m["status"] == "waiting" else 1,
                0 if m["kind"] == "multiplayer_room" else 1,
                -int(m.get("round_number", 0)),
            )
        )

        return {
            "type": "hall_state",
            "server_time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "online_players": online_players,
            "active_matches": active_matches,
            "recent_reports": match_history.list_match_summaries(limit=50),
        }

    def _handle_register_hall(self, payload: dict) -> dict:
        raw_name = payload.get("player_name")
        if isinstance(raw_name, str) and raw_name.strip():
            self.display_name = raw_name.strip()[:40]
        return self._build_hall_state()

    def _handle_get_hall_state(self, payload: dict) -> dict:
        raw_name = payload.get("player_name")
        if isinstance(raw_name, str) and raw_name.strip():
            self.display_name = raw_name.strip()[:40]
        return self._build_hall_state()

    def _handle_get_match_report(self, payload: dict) -> dict:
        match_id = str(payload.get("match_id", "")).strip()
        if not match_id:
            raise ValueError("match_id 不能为空。")
        report = match_history.get_match_report(match_id)
        if report is None:
            raise ValueError("未找到对应的战报记录。")
        return {"type": "match_report", "report": report}

    def _handle_create_room(self, payload: dict) -> dict:
        if "player_name" in payload and payload["player_name"] is not None:
            player_name = str(payload["player_name"]).strip()[:40]
            if not player_name:
                raise ValueError("玩家 ID 不能为空。")
        else:
            player_name = "房主"
        scenario_id = str(payload.get("scenario_id", "eastern_front"))
        save_data = payload.get("save_data")
        saved_state: MatchState | None = None
        save_meta: dict | None = None
        if save_data is not None:
            saved_state, save_meta = _load_saved_match(save_data)
            scenario_id = saved_state.scenario_id
        self._stop_spectating()
        self._leave_current_room()
        if payload.get("player_id") is not None:
            req_pid = str(payload["player_id"]).strip()
            if not req_pid or req_pid.startswith("ai_"):
                raise ValueError("Invalid player_id.")
            if self._writer is None:
                self.player_id = req_pid
        room = self._room_manager.create_room(
            self.player_id,
            player_name,
            scenario_id,
            saved_state=saved_state,
            save_meta=save_meta,
        )
        self._detach_spectators(notify=not (self.engine is not None and self.engine.state.game_winner))
        self.finalize_match(reason="player_left")
        self._set_ai()
        self.display_name = player_name
        self.room = room
        self.engine = None
        if self._writer is not None:
            self._room_manager.add_client(room, self._writer, self.player_id)
        return {"type": "lobby_state", "lobby": room.to_lobby_dict(self.player_id)}

    def _handle_join_room(self, payload: dict) -> dict:
        room_id = str(payload.get("room_id", ""))
        has_explicit_name = "player_name" in payload and payload["player_name"] is not None
        explicit_name = str(payload["player_name"]).strip()[:40] if has_explicit_name else ""
        player_name = explicit_name or "玩家"
        reconnect_token = str(payload.get("reconnect_token") or "").strip()
        self._stop_spectating()
        self._leave_current_room()
        room = self._room_manager.get_room(room_id)
        reconnected = False
        if payload.get("player_id") is not None:
            req_pid = str(payload["player_id"]).strip()
            if not req_pid or req_pid.startswith("ai_"):
                raise ValueError("Invalid player_id.")
            expected_token = room.reconnect_tokens.get(req_pid, "")
            token_valid = bool(
                reconnect_token
                and expected_token
                and secrets.compare_digest(expected_token, reconnect_token)
            )
            if token_valid:
                for stale_w, pid in list(room.clients.items()):
                    if stale_w is not self._writer and pid == req_pid:
                        room.clients.pop(stale_w, None)
                        try:
                            stale_w.close()
                        except OSError:
                            pass
                self.player_id = req_pid
                reconnected = True
            else:
                if any(w is not self._writer and pid == req_pid for w, pid in room.clients.items()):
                    raise PermissionError(f"Player ID {req_pid!r} is already active in room {room.room_id!r}.")
                if self._writer is not None and req_pid in room.players and req_pid != self.player_id and room.engine is not None:
                    raise PermissionError("Cannot claim another player's identity in an active match.")
                if self._writer is None or req_pid == self.player_id:
                    self.player_id = req_pid
        if reconnected and self.player_id in room.players and payload.get("player_name") in (None, ""):
            self.display_name = room.players[self.player_id]
        else:
            if has_explicit_name and not explicit_name:
                raise ValueError("玩家 ID 不能为空。")
            room.players[self.player_id] = player_name
            self.display_name = player_name
        room.issue_reconnect_token(self.player_id)
        room.offline.discard(self.player_id)
        if room.host_player_id in room.offline and not room.clients:
            room.host_player_id = self.player_id
        self._detach_spectators(notify=not (self.engine is not None and self.engine.state.game_winner))
        self.finalize_match(reason="player_left")
        self._set_ai()
        self.room = room
        self.engine = None
        if self._writer is not None:
            self._room_manager.add_client(room, self._writer, self.player_id)
        if room.engine is not None:
            return self._snapshot_reply()
        return {"type": "lobby_state", "lobby": room.to_lobby_dict(self.player_id)}

    def _handle_leave_room(self) -> dict:
        self._stop_spectating()
        self.finalize_match(reason="player_left")
        self._leave_current_room()
        return {"type": "left_room"}

    def _handle_spectate_match(self, payload: dict) -> dict:
        match_id = str(payload.get("match_id", "")).strip()
        if not match_id:
            raise ValueError("match_id 不能为空。")
        raw_name = payload.get("player_name")
        if isinstance(raw_name, str) and raw_name.strip():
            self.display_name = raw_name.strip()[:40]
        target: ClientSession | None = None
        for s in list(self._sessions):
            if (
                s is not self
                and s.room is None
                and s.solo_ai
                and s.engine is not None
                and not s.engine.state.game_winner
                and s.engine.state.match_id == match_id
            ):
                target = s
                break
        if target is None:
            raise ValueError("该 AI 对局已结束或不存在。")
        self._detach_spectators(notify=not (self.engine is not None and self.engine.state.game_winner))
        self.finalize_match(reason="player_left")
        self._set_ai()
        self.engine = None
        self._leave_current_room()
        self._stop_spectating()
        self._spectating_target = target
        target._spectators.add(self)
        return self._spectator_snapshot_reply(target)

    def _handle_leave_spectate(self) -> dict:
        self._stop_spectating()
        return {"type": "left_room"}

    def _handle_set_room_scenario(self, payload: dict) -> dict:
        if self.room is None:
            raise ValueError("Not in a room.")
        if self.room.host_player_id != self.player_id:
            raise PermissionError("Only the room host can change the scenario.")
        if self.room.engine is not None:
            raise ValueError("Match has already started.")
        if self.room.saved_state is not None:
            raise ValueError("从存档创建的房间无法切换剧本。")
        scenario_id = str(payload.get("scenario_id", ""))
        if scenario_id not in _SCENARIO_FILES:
            raise ValueError(f"Unknown scenario {scenario_id!r}.")
        self.room.scenario_id = scenario_id
        self.room.reset_country_assignments()
        return {"type": "lobby_state", "lobby": self.room.to_lobby_dict(self.player_id)}

    def _handle_select_room_country(self, payload: dict) -> dict:
        if self.room is None:
            raise ValueError("Not in a room.")
        cid = str(payload.get("country_id", ""))
        if cid not in self.room.country_assignments:
            raise ValueError(f"Unknown country {cid!r} for scenario {self.room.scenario_id!r}.")
        claim = bool(payload.get("claim", True))
        curr = self.room.country_assignments[cid]
        if self.room.engine is not None:
            if not claim:
                raise ValueError("对局中不能主动放弃国家。")
            if cid not in self.room.available_countries(self.player_id):
                raise PermissionError("该国家由在线玩家控制。")
            if curr != self.player_id:
                self.room.engine.transfer_country(cid, self.player_id)
                self.room.country_assignments[cid] = self.player_id
                for side, ids in _ALLIANCES.items():
                    if cid in ids:
                        self.room.surrender_votes.pop(side, None)
            return self._snapshot_reply()
        if claim:
            if curr is not None and curr != self.player_id:
                raise ValueError(f"{cid} is already claimed by another player.")
            self.room.country_assignments[cid] = self.player_id
        else:
            if curr == self.player_id or self.room.host_player_id == self.player_id:
                self.room.country_assignments[cid] = None
        return {"type": "lobby_state", "lobby": self.room.to_lobby_dict(self.player_id)}

    def _handle_start_room_match(self, payload: dict) -> dict:
        if self.room is None:
            raise ValueError("Not in a room.")
        if self.room.host_player_id != self.player_id:
            raise PermissionError("Only the room host can start the match.")
        if self.room.engine is not None:
            return self._snapshot_reply()
        if not any(pid is not None for pid in self.room.country_assignments.values()):
            raise ValueError("At least one country must be claimed by a player.")
        players = {
            cid: (pid if pid is not None else f"ai_{cid}")
            for cid, pid in self.room.country_assignments.items()
        }
        if self.room.saved_state is not None:
            restored = remap_state_players(
                self.room.saved_state,
                players,
                scheduler_player_id=self.room.host_player_id,
            )
            engine = GameEngine(restored)
            # Build each player's view before committing the lobby transition.
            for pid in self.room.players:
                if pid != self.player_id:
                    restored.to_snapshot(viewer_player_id=pid)
            snapshot = restored.to_snapshot(viewer_player_id=self.player_id)
            self.room.with_room_info(snapshot, self.player_id)
            self.room.engine = engine
            self.room.started_at = time()
            self.room.history_recorded_match_id = ""
            self.room.final_report_cache = None
            return {"type": "state_snapshot", "state": snapshot,
                    "is_room_host": True, "my_player_id": self.player_id}
        scenario_path = _scenario_path(self.room.scenario_id)
        officers = OfficerAssignments(scheduler=self.room.host_player_id)
        engine = GameEngine.from_scenario(players, officers, scenario_path=scenario_path)
        if payload.get("auto_settle_economy", True):
            engine.settle_economy(self.room.host_player_id, expected_round=1)
        self.room.engine = engine
        self.room.started_at = time()
        self.room.history_recorded_match_id = ""
        self.room.final_report_cache = None
        return self._snapshot_reply()

    def _handle_start_solo(self, payload: dict) -> dict:
        scenario_id = payload.get("scenario_id", "eastern_front")
        ai = payload.get("solo_ai") is True
        requested_provider = self._resolve_requested_provider(payload) if ai else ""
        use_online_ai = requested_provider in ("deepseek", "gemini_cli")
        if "player_name" in payload and payload["player_name"] is not None:
            player_name = str(payload["player_name"]).strip()[:40]
            if not player_name:
                raise ValueError("玩家 ID 不能为空。")
        else:
            player_name = ""
        if ai and (scenario_id != "eastern_front" or payload.get("country_id") not in ("GER", "SOV")):
            raise ValueError("AI 对局目前仅支持东线战场德国或苏联。")
        if scenario_id not in _SCENARIO_FILES:
            raise ValueError(f"Unknown scenario {scenario_id!r}.")
        scenario_path = _scenario_path(scenario_id)

        country_id = payload.get("country_id")
        scenario_data = _read_config(scenario_path)
        scenario_countries = scenario_data["countries"]
        if not isinstance(country_id, str) or country_id not in scenario_countries:
            raise ValueError(f"Unknown country {country_id!r} for scenario {scenario_id!r}.")
        if use_online_ai:
            self._authorize_deepseek(payload, consume=True)

        players = {
            cid: self.player_id if cid == country_id else f"ai_{cid}"
            for cid in scenario_countries
        }
        officers = OfficerAssignments(scheduler=self.player_id)
        engine = GameEngine.from_scenario(players, officers, scenario_path=scenario_path)
        if payload.get("auto_settle_economy", True):
            engine.settle_economy(self.player_id, expected_round=1)
        self._detach_spectators(notify=not (self.engine is not None and self.engine.state.game_winner))
        self.finalize_match(reason="player_left")
        self._stop_spectating()
        self._leave_current_room()
        self._human_player_name = player_name
        if player_name:
            self.display_name = player_name
        self._match_started_at = time()
        self._history_recorded_match_id = ""
        self._final_report_cache = None
        self.engine = engine
        ai_cid = "SOV" if country_id == "GER" else "GER"
        self._set_ai(ai, use_online_ai, human_cid=country_id, ai_cid=ai_cid, provider=requested_provider)
        return self._snapshot_reply()

    def _handle_start_solo_from_save(self, payload: dict) -> dict:
        if "player_name" in payload and payload["player_name"] is not None:
            player_name = str(payload["player_name"]).strip()[:40]
            if not player_name:
                raise ValueError("玩家 ID 不能为空。")
        else:
            player_name = ""
        save_data = payload.get("save_data")
        restored, _meta = _load_saved_match(save_data)
        if not player_name and isinstance(save_data, dict):
            saved_name = save_data.get("human_player_name")
            if isinstance(saved_name, str):
                player_name = saved_name.strip()[:40]
        country_ids = list(restored.countries.keys())
        primary_cid = save_data.get("selected_country_id")
        ai = save_data.get("solo_ai") is True
        if ai:
            if restored.scenario_id != "eastern_front" or set(country_ids) != {"GER", "SOV"}:
                raise ValueError("Invalid AI scenario.")
            if primary_cid not in ("GER", "SOV"):
                primary_cid = "GER"
        if primary_cid not in country_ids:
            primary_cid = next(
                (cid for cid, c in restored.countries.items()
                 if c.player_id == restored.round_state.officers.scheduler),
                country_ids[0],
            )
        players = {
            cid: (self.player_id if cid == primary_cid else f"ai_{cid}")
            for cid in country_ids
        }
        remapped = remap_state_players(restored, players, scheduler_player_id=self.player_id)
        try:
            meter = Meter(save_data.get("deepseek_usage")) if ai else None
        except (KeyError, TypeError, ValueError, OverflowError):
            raise ValueError("存档中的 AI 用量记录无效。") from None
        saved_provider = str(save_data.get("ai_provider") or ("deepseek" if save_data.get("deepseek") is True else ""))
        requested_provider = self._resolve_requested_provider(payload, fallback=saved_provider) if ai else ""
        if ai and saved_provider in _RL_LABELS and not payload.get("ai_provider") and not requested_provider:
            requested_provider = saved_provider
        use_online_ai = requested_provider in ("deepseek", "gemini_cli")
        if use_online_ai:
            self._authorize_deepseek(payload, consume=False)
        self._detach_spectators(notify=not (self.engine is not None and self.engine.state.game_winner))
        self.finalize_match(reason="player_left")
        self._stop_spectating()
        self._leave_current_room()
        self._human_player_name = player_name
        if player_name:
            self.display_name = player_name
        self._match_started_at = time()
        self._history_recorded_match_id = ""
        self._final_report_cache = None
        self.engine = GameEngine(remapped)
        ai_cid = "SOV" if primary_cid == "GER" else "GER"
        self._set_ai(
            ai, use_online_ai, save_data.get("deepseek_attempted") is True,
            meter, human_cid=primary_cid, ai_cid=ai_cid, memory=save_data.get("ai_memory"),
            provider=requested_provider, resumed=True,
        )
        if (self._ai_provider in _RL_LABELS and self._ai_provider == saved_provider
                and save_data.get("rl_status") == "fallback"):
            self._ai_status = "fallback"
        attempted = save_data.get("deepseek_combat_attempted", [])
        if self._deepseek and isinstance(attempted, list):
            self._battle_attempts = {(remapped.round_state.round_number, t) for t in attempted
                                     if isinstance(t, str) and t in remapped.combat_sessions}
            if self._battle_attempts and self._ai_status == "ready":
                self._ai_status = "restored"
        reply = self._snapshot_reply()
        reply["state"]["selected_country_id"] = primary_cid
        return reply

    def _handle_export_save(self, payload: dict) -> dict:
        eng = self._require_engine()
        if self.room is not None and self.player_id != self.room.host_player_id:
            raise PermissionError("多人模式下仅房主可以存档。")
        save_name = str(payload.get("name", "")).strip()
        mode = "multiplayer" if self.room is not None else "solo"
        save_data = serialize_match_state(eng.state, mode=mode, name=save_name)
        if self.solo_ai:
            self._update_ai_memory(eng.state)
            save_data.update(solo_ai=True, selected_country_id=self._human_cid, ai_country_id=self._ai_cid)
            if self._human_player_name:
                save_data["human_player_name"] = self._human_player_name
            if self._ai_memory:
                save_data["ai_memory"] = {
                    k: (list(v) if isinstance(v, list) else v) for k, v in self._ai_memory.items()
                }
            if self._ai_provider in _RL_LABELS:
                save_data["ai_provider"] = self._ai_provider
                if self._rl_fallback():
                    save_data["rl_status"] = "fallback"
            if self._deepseek:
                save_data.update(
                    deepseek=True,
                    ai_provider=self._ai_provider or "deepseek",
                    deepseek_attempted=self._attempted == eng.state.round_state,
                )
                save_data["deepseek_combat_attempted"] = [
                    t for t in eng.state.combat_sessions
                    if (eng.state.round_state.round_number, t) in self._battle_attempts
                ]
            if self._deepseek or self.meter.rows or self.meter.blocked:
                save_data["deepseek_usage"] = self.meter.export()
            # Regenerate unrevealed offline decisions on load.
            raw = save_data["state"]
            if eng.state.round_state.phase.name == "PLANNING" and not eng.state.turn_order_picker_queue:
                raw["planning_bids"].pop(self._ai_cid, None)
                raw["planning_orders"].pop(self._ai_cid, None)
            if eng.state.round_state.phase.name == "PRODUCTION" and not eng.state.production_assigning:
                raw["production_orders"].pop(self._ai_cid, None)
                raw["phase_confirmations"] = [c for c in raw["phase_confirmations"] if c != self._ai_cid]
        return {"type": "save_exported", "save_data": save_data}

    def _handle_settle_economy(self, payload: dict) -> dict:
        eng = self._require_room_host_or_actor(self._require_engine())
        expected_round = payload.get("expected_round")
        if type(expected_round) is not int:
            raise ValueError("expected_round must be an integer.")
        eng.settle_economy(self._advance_actor(eng), expected_round=expected_round)
        return self._snapshot_reply()

    def _handle_submit_planning(self, payload: dict) -> dict:
        country_id = payload.get("country_id")
        oil_bid = payload.get("oil_bid", 0)
        orders = payload.get("orders", [])
        if (
            not isinstance(country_id, str)
            or type(oil_bid) is not int
            or not isinstance(orders, list)
        ):
            raise ValueError("Invalid planning payload.")
        eng = self._require_country_owner(country_id)
        eng.submit_planning(country_id, oil_bid, orders)
        return self._snapshot_reply()

    def _handle_cancel_planning(self, payload: dict) -> dict:
        country_id = payload.get("country_id")
        if not isinstance(country_id, str):
            raise ValueError("Invalid country_id.")
        eng = self._require_country_owner(country_id)
        eng.cancel_planning(country_id)
        return self._snapshot_reply()

    def _handle_pick_turn_order_slot(self, payload: dict) -> dict:
        country_id = payload.get("country_id")
        slot_index = payload.get("slot_index")
        if not isinstance(country_id, str) or type(slot_index) is not int:
            raise ValueError("Invalid turn-order pick payload.")
        eng = self._require_country_owner(country_id)
        eng.pick_turn_order_slot(self._advance_actor(eng), country_id, slot_index)
        return self._snapshot_reply()

    def _handle_resolve_movement(self, payload: dict) -> dict:
        eng = self._require_room_host_or_actor(self._require_engine())
        expected_round = payload.get("expected_round")
        if type(expected_round) is not int:
            raise ValueError("expected_round must be an integer.")
        eng.resolve_movement(self._advance_actor(eng), expected_round=expected_round)
        return self._snapshot_reply()

    def _handle_execute_movement_order(self, payload: dict) -> dict:
        country_id = payload.get("country_id")
        order_index = payload.get("order_index")
        raw_leave = payload.get("leave_strength")
        if not isinstance(country_id, str) or type(order_index) is not int:
            raise ValueError("Invalid execute_movement_order payload.")
        leave_strength: dict[str, int] | None = None
        if raw_leave is not None:
            if not isinstance(raw_leave, dict) or not all(
                isinstance(k, str) and type(v) is int and v >= 0
                for k, v in raw_leave.items()
            ):
                raise ValueError("Invalid leave_strength payload.")
            leave_strength = raw_leave
        eng = self._require_country_owner(country_id)
        choices = payload.get("leave_by_tile")
        if choices is not None:
            if not isinstance(choices, dict) or not all(isinstance(v, dict) for v in choices.values()):
                raise ValueError("Invalid leave_by_tile payload.")
            if payload.get("version") != eng.state.version:
                raise ValueError("局面已变化，请重新执行移动指令。")
        raw_path = payload.get("path")
        explicit_path: list[str] | None = None
        if raw_path is not None:
            if not isinstance(raw_path, list) or not all(isinstance(t, str) and t for t in raw_path):
                raise ValueError("Invalid path payload.")
            if payload.get("version") is not None and payload.get("version") != eng.state.version:
                raise ValueError("局面已变化，请重新执行移动指令。")
            explicit_path = list(raw_path)
        try:
            eng.execute_movement_order(
                self._advance_actor(eng), country_id, order_index,
                leave_strength=leave_strength, leave_by_tile=choices,
                path=explicit_path,
            )
        except RouteChoiceRequired as pending_route:
            return {
                "type": "movement_route_choice", "order_index": order_index,
                "country_id": country_id, "version": eng.state.version, **pending_route.info,
            }
        except PinChoiceRequired as pending:
            return {
                "type": "movement_pin_choice", "order_index": order_index,
                "country_id": country_id, "version": eng.state.version, **pending.info,
            }
        return self._snapshot_reply()

    def _handle_skip_movement_order(self, payload: dict) -> dict:
        country_id = payload.get("country_id")
        order_index = payload.get("order_index")
        if not isinstance(country_id, str) or type(order_index) is not int:
            raise ValueError("Invalid skip_movement_order payload.")
        eng = self._require_country_owner(country_id)
        eng.skip_movement_order(self._advance_actor(eng), country_id, order_index)
        return self._snapshot_reply()

    def _handle_dispatch_carrier_aircraft(self, payload: dict) -> dict:
        country_id = payload.get("country_id")
        fleet_unit_id = payload.get("fleet_unit_id")
        to_tile_id = payload.get("to_tile_id")
        if not isinstance(country_id, str) or not isinstance(fleet_unit_id, str) or not isinstance(to_tile_id, str):
            raise ValueError("Invalid dispatch_carrier_aircraft payload.")
        eng = self._require_country_owner(country_id)
        eng.dispatch_carrier_aircraft(self._advance_actor(eng), country_id, fleet_unit_id, to_tile_id)
        return self._snapshot_reply()

    def _handle_finish_carrier_phase(self, payload: dict | None = None) -> dict:
        cid = payload.get("country_id") if isinstance(payload, dict) else None
        if isinstance(cid, str) and cid:
            eng = self._require_country_owner(cid)
        else:
            self._require_room_host_if_multiplayer()
            eng = self._require_engine()
        eng.finish_carrier_phase(self._advance_actor(eng), cid if isinstance(cid, str) else None)
        return self._snapshot_reply()

    def _handle_deduct_country_resources(self, payload: dict) -> dict:
        country_id = payload.get("country_id")
        deltas = payload.get("deltas")
        if not isinstance(country_id, str) or not isinstance(deltas, dict):
            raise ValueError("Invalid deduct_country_resources payload.")
        eng = self._require_engine()
        if self.room is not None and self.player_id != self.room.host_player_id:
            eng = self._require_country_owner(country_id)
        eng.deduct_country_resources(country_id, deltas)
        return self._snapshot_reply()

    def _handle_destroy_tile_infrastructure(self, payload: dict) -> dict:
        self._require_room_host_if_multiplayer()
        eng = self._require_engine()
        tid = payload.get("tile_id")
        if not isinstance(tid, str):
            raise ValueError("Invalid destroy_tile_infrastructure payload.")
        eng.destroy_tile_infrastructure(tid)
        return self._snapshot_reply()

    def _handle_destroy_pending_deployment(self, payload: dict) -> dict:
        cid = payload.get("country_id")
        tid = payload.get("tile_id")
        troop = payload.get("troop", "")
        if not isinstance(cid, str) or not isinstance(tid, str) or not isinstance(troop, str):
            raise ValueError("Invalid destroy_pending_deployment payload.")
        self._require_country_owner(cid).destroy_pending_deployment(cid, tid, troop)
        return self._snapshot_reply()

    def _handle_resolve_tile_battle(self, payload: dict) -> dict:
        self._require_room_host_if_multiplayer()
        eng = self._require_engine()
        tile_id = payload.get("tile_id")
        surviving_units = payload.get("surviving_units")
        if not isinstance(tile_id, str) or not isinstance(surviving_units, list):
            raise ValueError("Invalid resolve_tile_battle payload.")
        if self.room is not None or tile_id in eng.state.combat_sessions:
            raise ValueError("请通过战斗面板结算。")
        eng.resolve_tile_battle(tile_id, surviving_units, controller=payload.get("controller"), medals=payload.get("medals"))
        return self._snapshot_reply()

    def _handle_finish_combat_phase(self, payload: dict | None = None) -> dict:
        cid = payload.get("country_id") if isinstance(payload, dict) else None
        if isinstance(cid, str) and cid:
            eng = self._require_country_owner(cid)
        else:
            self._require_room_host_if_multiplayer()
            eng = self._require_engine()
        eng.finish_combat_phase(self._advance_actor(eng), cid if isinstance(cid, str) else None)
        return self._snapshot_reply()

    def _handle_append_battle_report(self, payload: dict) -> dict:
        eng = self._require_room_host_or_actor(self._require_engine())
        report = payload.get("report")
        if not isinstance(report, dict):
            raise ValueError("Invalid append_battle_report payload.")
        eng.append_battle_report(report)
        return self._snapshot_reply()

    def _handle_execute_sea_raid(self, payload: dict) -> dict:
        eng = self._require_engine()
        sea_tid = payload.get("sea_tile_id")
        if not isinstance(sea_tid, str):
            raise ValueError("Invalid execute_sea_raid payload.")
        if self.room is not None or self.solo_ai:
            raids = eng.state._compute_pending_sea_raids()
            target_raid = next((r for r in raids if r["sea_tile_id"] == sea_tid), None)
            if target_raid is None:
                raise ValueError(f"No pending sea raid on {sea_tid!r}.")
            raiders = target_raid.get("raider_countries", [])
            if not any(
                eng.state.countries[cid].player_id == self.player_id
                for cid in raiders
                if cid in eng.state.countries
            ):
                raise PermissionError("Only the raiding fleet/air owner can execute this raid.")
        assignments = payload.get("assignments")
        if "assignments" in payload and not isinstance(assignments, dict):
            raise ValueError("Invalid sea raid assignments.")
        eng.execute_sea_raid(sea_tid, assignments=assignments)
        return self._snapshot_reply()

    def _handle_land_air_unit(self, payload: dict) -> dict:
        country_id = payload.get("country_id")
        unit_id = payload.get("unit_id")
        to_tile_id = payload.get("to_tile_id")
        if not isinstance(country_id, str) or not isinstance(unit_id, str) or not isinstance(to_tile_id, str):
            raise ValueError("Invalid land_air_unit payload.")
        eng = self._require_country_owner(country_id)
        eng.land_air_unit(country_id, unit_id, to_tile_id)
        return self._snapshot_reply()

    def _handle_merge_units(self, payload: dict) -> dict:
        country_id = payload.get("country_id")
        source_unit_id = payload.get("source_unit_id")
        target_unit_id = payload.get("target_unit_id")
        if not isinstance(country_id, str) or not isinstance(source_unit_id, str) or not isinstance(target_unit_id, str):
            raise ValueError("Invalid merge_units payload.")
        eng = self._require_country_owner(country_id)
        eng.merge_units(country_id, source_unit_id, target_unit_id)
        return self._units_update_reply()

    def _handle_split_unit(self, payload: dict) -> dict:
        country_id = payload.get("country_id")
        source_unit_id = payload.get("source_unit_id")
        split_strength = payload.get("split_strength")
        if not isinstance(country_id, str) or not isinstance(source_unit_id, str) or not isinstance(split_strength, dict):
            raise ValueError("Invalid split_unit payload.")
        eng = self._require_country_owner(country_id)
        eng.split_unit(country_id, source_unit_id, split_strength)
        return self._units_update_reply()

    def _handle_finish_refit_phase(self, payload: dict | None = None) -> dict:
        cid = payload.get("country_id") if isinstance(payload, dict) else None
        if isinstance(cid, str) and cid:
            eng = self._require_country_owner(cid)
        else:
            self._require_room_host_if_multiplayer()
            eng = self._require_engine()
        eng.finish_refit_phase(self._advance_actor(eng), cid if isinstance(cid, str) else None)
        return self._snapshot_reply()

    def _handle_resolve_morale(self, payload: dict | None = None) -> dict:
        cid = payload.get("country_id") if isinstance(payload, dict) else None
        if isinstance(cid, str) and cid:
            eng = self._require_country_owner(cid)
        else:
            self._require_room_host_if_multiplayer()
            eng = self._require_engine()
        eng.resolve_morale(self._advance_actor(eng), cid if isinstance(cid, str) else None)
        return self._snapshot_reply()

    def _handle_spend_medal_reduce_stress(self, payload: dict) -> dict:
        cid = payload.get("country_id")
        count = payload.get("count", 1)
        if not isinstance(cid, str) or type(count) is not int:
            raise ValueError("Invalid spend_medal_reduce_stress payload.")
        eng = self._require_country_owner(cid)
        eng.spend_medal_reduce_stress(cid, count)
        return self._snapshot_reply()

    def _handle_spend_medals_reduce_status(self, payload: dict) -> dict:
        cid = payload.get("country_id")
        if not isinstance(cid, str):
            raise ValueError("Invalid spend_medals_reduce_status payload.")
        eng = self._require_country_owner(cid)
        eng.spend_medals_reduce_status(cid)
        return self._snapshot_reply()

    def _handle_discard_morale_resources(self, payload: dict) -> dict:
        cid = payload.get("country_id")
        payment = payload.get("payment")
        if not isinstance(cid, str) or not isinstance(payment, dict):
            raise ValueError("Invalid discard_morale_resources payload.")
        eng = self._require_country_owner(cid)
        eng.discard_morale_resources(cid, payment)
        return self._snapshot_reply()

    def _handle_desert_morale_troop(self, payload: dict) -> dict:
        cid = payload.get("country_id")
        uid = payload.get("unit_id")
        troop = payload.get("troop")
        count = payload.get("count", 1)
        if not isinstance(cid, str) or not isinstance(uid, str) or not isinstance(troop, str) or type(count) is not int:
            raise ValueError("Invalid desert_morale_troop payload.")
        eng = self._require_country_owner(cid)
        eng.desert_morale_troop(cid, uid, troop, count)
        return self._snapshot_reply()

    def _handle_finish_morale_penalties(self, payload: dict | None = None) -> dict:
        cid = payload.get("country_id") if isinstance(payload, dict) else None
        if isinstance(cid, str) and cid:
            eng = self._require_country_owner(cid)
        else:
            self._require_room_host_if_multiplayer()
            eng = self._require_engine()
        eng.finish_morale_penalties(self._advance_actor(eng), cid if isinstance(cid, str) else None)
        return self._snapshot_reply()

    def _handle_submit_production(self, payload: dict) -> dict:
        cid = payload.get("country_id")
        units = payload.get("units", {})
        relief_count = payload.get("relief_count", 0)
        relief_payment = payload.get("relief_payment", {})
        if (
            not isinstance(cid, str)
            or not isinstance(units, dict)
            or type(relief_count) is not int
            or not isinstance(relief_payment, dict)
        ):
            raise ValueError("Invalid submit_production payload.")
        eng = self._require_country_owner(cid)
        eng.submit_production(
            self._advance_actor(eng), cid, units, relief_count, relief_payment
        )
        return self._snapshot_reply()

    def _handle_cancel_production(self, payload: dict) -> dict:
        cid = payload.get("country_id")
        if not isinstance(cid, str):
            raise ValueError("Invalid cancel_production payload.")
        eng = self._require_country_owner(cid)
        eng.cancel_production(cid)
        return self._snapshot_reply()

    def _handle_execute_trade(self, payload: dict) -> dict:
        cid = payload.get("country_id")
        tid = payload.get("neutral_tile_id")
        give_res = payload.get("give_resource")
        if not isinstance(cid, str) or not isinstance(tid, str) or not isinstance(give_res, str):
            raise ValueError("Invalid execute_trade payload.")
        eng = self._require_country_owner(cid)
        eng.execute_trade(cid, tid, give_res)
        return self._snapshot_reply()

    def _handle_break_soviet_japanese_pact(self, payload: dict) -> dict:
        cid = payload.get("country_id")
        if not isinstance(cid, str):
            raise ValueError("Invalid break_soviet_japanese_pact payload.")
        eng = self._require_country_owner(cid)
        eng.break_soviet_japanese_pact(cid)
        return self._snapshot_reply()

    def _handle_combat_open_session(self, payload: dict) -> dict:
        tid = payload.get("tile_id")
        if not isinstance(tid, str):
            raise ValueError("Invalid combat_open_session payload.")
        eng = self._require_engine()
        self._require_combat_tile_participant(eng, tid)
        eng.combat_open_session(tid)
        return self._combat_session_reply(tid)

    def _handle_combat_set_stance(self, payload: dict) -> dict:
        cid = payload.get("country_id")
        tid = payload.get("tile_id")
        updates = payload.get("updates", [])
        if not isinstance(cid, str) or not isinstance(tid, str) or not isinstance(updates, list):
            raise ValueError("Invalid combat_set_stance payload.")
        eng = self._require_country_owner(cid)
        eng.combat_set_stance(cid, tid, updates)
        return self._combat_session_update_reply(tid)

    def _handle_combat_confirm(self, payload: dict) -> dict:
        cid = payload.get("country_id")
        tid = payload.get("tile_id")
        confirmed = bool(payload.get("confirmed", True))
        if not isinstance(cid, str) or not isinstance(tid, str):
            raise ValueError("Invalid combat_confirm payload.")
        eng = self._require_country_owner(cid)
        eng.combat_confirm(cid, tid, confirmed)
        if confirmed and self.room is None and not self.solo_ai:
            sess = eng.state.combat_sessions.get(tid)
            if sess is not None:
                for p in list(sess.get("participants", [])):
                    if p != cid and p not in sess.get("confirmed_countries", []):
                        eng.combat_confirm(p, tid, True)
        eng.combat_auto_roll(tid)
        sess_after = eng.state.combat_sessions.get(tid)
        if isinstance(sess_after, dict) and sess_after.get("stage") == "setup":
            return self._combat_session_reply(tid)
        return self._snapshot_reply()

    def _handle_combat_roll_or_advance(self, payload: dict) -> dict:
        tid = payload.get("tile_id")
        cid = payload.get("country_id")
        if not isinstance(tid, str) or not isinstance(cid, str) or not cid:
            raise ValueError("Invalid combat_roll_or_advance payload.")
        eng = self._require_country_owner(cid)
        if self.room is None:
            sess = eng.state.combat_sessions.get(tid)
            if sess is not None and not sess.get("rolled", False):
                eng.combat_roll_or_advance(tid, country_id=cid)
                sess = eng.state.combat_sessions.get(tid)
                if sess is not None and not sess.get("rolled", False) and sess.get("stage") not in ("setup", "done"):
                    for p in list(sess.get("participants", [])):
                        sess_cur = eng.state.combat_sessions.get(tid)
                        if sess_cur is None or sess_cur.get("rolled", False) or sess_cur.get("stage") in ("setup", "done"):
                            break
                        if p not in sess_cur.get("roll_confirmations", []):
                            eng.combat_roll_or_advance(tid, country_id=p)
                eng.combat_auto_roll(tid)
                return self._snapshot_reply()
        eng.combat_roll_or_advance(tid, country_id=cid)
        eng.combat_auto_roll(tid)
        return self._snapshot_reply()

    def _handle_combat_assign_hit(self, payload: dict) -> dict:
        cid = payload.get("country_id")
        tid = payload.get("tile_id")
        color = payload.get("color")
        troop = payload.get("troop")
        stance = payload.get("stance")
        actor_cid = payload.get("actor_country_id")
        unit_id = payload.get("unit_id")
        if not all(isinstance(x, str) and x for x in (cid, tid, color, troop, stance, actor_cid)):
            raise ValueError("Invalid combat_assign_hit payload.")
        if unit_id is not None and not isinstance(unit_id, str):
            raise ValueError("Invalid unit_id.")
        eng = self._require_country_owner(actor_cid)
        eng.combat_assign_hit(cid, tid, color, troop, stance, actor_country_id=actor_cid, unit_id=unit_id)
        eng.combat_auto_roll(tid)
        return self._combat_session_reply(tid, allow_incremental=True)

    def _handle_combat_decline_escort(self, payload: dict) -> dict:
        cid = payload.get("country_id")
        tid = payload.get("tile_id")
        if not isinstance(cid, str) or not isinstance(tid, str):
            raise ValueError("Invalid combat_decline_escort payload.")
        eng = self._require_country_owner(cid)
        eng.combat_decline_escort(cid, tid)
        eng.combat_auto_roll(tid)
        return self._combat_session_reply(tid, allow_incremental=True)

    def _handle_combat_assign_bombing_die(self, payload: dict) -> dict:
        cid = payload.get("country_id")
        tid = payload.get("tile_id")
        target_kind = payload.get("target_kind")
        target_key = payload.get("target_key", "")
        color = payload.get("color", "black")
        if not all(isinstance(x, str) for x in (cid, tid, target_kind, target_key, color)):
            raise ValueError("Invalid combat_assign_bombing_die payload.")
        eng = self._require_country_owner(cid)
        # Two allies can click the same die before the updated snapshot reaches them.
        pending = eng.state.combat_sessions.get(tid, {}).get("pending_bombing", {})
        if "die_id" in payload and payload["die_id"] != pending.get("die_id", ""):
            raise ValueError("该轰炸骰已结算，请选择当前骰子的目标。")
        eng.combat_assign_bombing_die(cid, tid, color, target_kind, target_key)
        eng.combat_auto_roll(tid)
        return self._snapshot_reply()

    def _handle_combat_repair_unit(self, payload: dict) -> dict:
        cid = payload.get("country_id")
        tid = payload.get("tile_id")
        troop = payload.get("troop")
        stance = payload.get("stance")
        resource = payload.get("resource", "osr")
        if not all(isinstance(x, str) for x in (cid, tid, troop, stance, resource)):
            raise ValueError("Invalid combat_repair_unit payload.")
        eng = self._require_country_owner(cid)
        eng.combat_repair_unit(cid, tid, troop, stance, resource)
        return self._snapshot_reply()

    def _handle_combat_retreat_sub(self, payload: dict) -> dict:
        cid = payload.get("country_id")
        tid = payload.get("tile_id")
        dest_tid = payload.get("dest_tile_id")
        if not all(isinstance(x, str) and x for x in (cid, tid, dest_tid)):
            raise ValueError("Invalid combat_retreat_sub payload.")
        eng = self._require_country_owner(cid)
        eng.combat_retreat_sub(cid, tid, dest_tid)
        return self._snapshot_reply()

    def _handle_combat_finalize(self, payload: dict) -> dict:
        tid = payload.get("tile_id")
        cid = payload.get("country_id")
        if not isinstance(tid, str) or not isinstance(cid, str):
            raise ValueError("Invalid combat_finalize payload.")
        eng = self._require_country_owner(cid)
        eng.combat_finalize(tid, country_id=cid, controller=payload.get("controller"), medals=payload.get("medals"))
        return self._snapshot_reply()

    def _handle_assign_production_unit(self, payload: dict) -> dict:
        cid = payload.get("country_id")
        tid = payload.get("tile_id")
        troop = payload.get("troop")
        count = payload.get("count", 1)
        if not isinstance(cid, str) or not isinstance(tid, str) or not isinstance(troop, str) or type(count) is not int:
            raise ValueError("Invalid assign_production_unit payload.")
        eng = self._require_country_owner(cid)
        eng.assign_production_unit(cid, tid, troop, count)
        if cid == "CHN" and troop == "inf":
            return self._snapshot_reply()
        return self._production_assignment_reply()

    def _handle_unassign_production_unit(self, payload: dict) -> dict:
        cid = payload.get("country_id")
        tid = payload.get("tile_id")
        troop = payload.get("troop")
        count = payload.get("count", 1)
        if not isinstance(cid, str) or not isinstance(tid, str) or not isinstance(troop, str) or type(count) is not int:
            raise ValueError("Invalid unassign_production_unit payload.")
        eng = self._require_country_owner(cid)
        eng.unassign_production_unit(cid, tid, troop, count)
        if cid == "CHN" and troop == "inf":
            return self._snapshot_reply()
        return self._production_assignment_reply()

    def _handle_discard_production_unit(self, payload: dict) -> dict:
        cid = payload.get("country_id")
        troop = payload.get("troop")
        count = payload.get("count", 1)
        if not isinstance(cid, str) or not isinstance(troop, str) or not isinstance(count, int):
            raise ValueError("Invalid discard_production_unit payload.")
        eng = self._require_country_owner(cid)
        eng.discard_production_unit(cid, troop, count)
        return self._production_assignment_reply()

    def _handle_finish_production_assignment(self, payload: dict | None = None) -> dict:
        cid = payload.get("country_id") if isinstance(payload, dict) else None
        if isinstance(cid, str) and cid:
            eng = self._require_country_owner(cid)
        else:
            self._require_room_host_if_multiplayer()
            eng = self._require_engine()
        eng.finish_production_assignment(self._advance_actor(eng), cid if isinstance(cid, str) else None)
        return self._snapshot_reply()

    def _handle_deploy_create_unit(self, payload: dict) -> dict:
        cid = payload.get("country_id")
        tid = payload.get("tile_id")
        strength = payload.get("deploy_strength")
        if not isinstance(cid, str) or not isinstance(tid, str) or not isinstance(strength, dict):
            raise ValueError("Invalid deploy_create_unit payload.")
        eng = self._require_country_owner(cid)
        eng.deploy_create_unit(cid, tid, strength)
        return self._units_update_reply()

    def _handle_deploy_add_to_unit(self, payload: dict) -> dict:
        cid = payload.get("country_id")
        tid = payload.get("tile_id")
        target_uid = payload.get("target_unit_id")
        strength = payload.get("deploy_strength")
        if not isinstance(cid, str) or not isinstance(tid, str) or not isinstance(target_uid, str) or not isinstance(strength, dict):
            raise ValueError("Invalid deploy_add_to_unit payload.")
        eng = self._require_country_owner(cid)
        eng.deploy_add_to_unit(cid, tid, target_uid, strength)
        return self._units_update_reply()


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

    if opcode >= 0x8 and length > 125:
        raise ValueError("WebSocket control frame payload too large.")
    if length > _MAX_WS_PAYLOAD_BYTES:
        raise ValueError("WebSocket frame exceeds maximum allowed size.")

    mask_key = await reader.readexactly(4) if masked else b""
    payload = await reader.readexactly(length)
    if masked:
        payload = bytes(byte ^ mask_key[index % 4] for index, byte in enumerate(payload))
    return fin, opcode, payload


async def _perform_handshake(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, session: ClientSession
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
        request_line = lines[0] if lines else ""
        parts = request_line.split(" ")
        method = parts[0].upper() if len(parts) >= 1 else ""
        path = parts[1].split("?", 1)[0] if len(parts) >= 2 else ""
        if method in ("GET", "HEAD") and path in ("/health", "/healthz"):
            body = json.dumps({"status": "ok", "version": __version__}).encode("utf-8")
            header = (
                "HTTP/1.1 200 OK\r\n"
                "Content-Type: application/json\r\n"
                f"Content-Length: {len(body)}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii")
            writer.write(header if method == "HEAD" else header + body)
            await writer.drain()
            return False
        writer.write(b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n")
        await writer.drain()
        return False

    peer = writer.get_extra_info("peername")
    session.allow_deepseek = bool(peer and peer[0] in ("127.0.0.1", "::1") and "origin" not in headers)
    session._client_ip = _extract_client_ip(writer, headers)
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


_WRITER_LOCKS: weakref.WeakKeyDictionary[asyncio.StreamWriter, asyncio.Lock] = weakref.WeakKeyDictionary()


def _writer_lock(writer: asyncio.StreamWriter) -> asyncio.Lock:
    lock = _WRITER_LOCKS.get(writer)
    if lock is None:
        lock = asyncio.Lock()
        _WRITER_LOCKS[writer] = lock
    return lock


async def _send_ws_frame(writer: asyncio.StreamWriter, frame: bytes) -> None:
    async with _writer_lock(writer):
        if writer.is_closing():
            return
        writer.write(frame)
        await writer.drain()


async def _send_ws_json(writer: asyncio.StreamWriter, obj: dict) -> None:
    await _send_ws_frame(writer, encode_ws_frame(0x1, json.dumps(obj).encode("utf-8")))


async def _broadcast_room(
    room: Room,
    msg_type: str,
    shared_payload: dict | None = None,
    cached_sender: tuple[asyncio.StreamWriter, dict] | None = None,
) -> None:
    peers = list(room.clients.items())
    if not peers:
        return
    shared_frame: bytes | None = (
        encode_ws_frame(0x1, json.dumps(shared_payload).encode("utf-8"))
        if shared_payload is not None
        else None
    )

    async def _send_one(peer_writer: asyncio.StreamWriter, pid: str) -> None:
        try:
            if shared_frame is not None:
                await _send_ws_frame(peer_writer, shared_frame)
            elif cached_sender is not None and peer_writer is cached_sender[0]:
                await _send_ws_json(peer_writer, cached_sender[1])
            elif msg_type == "state_snapshot" and room.engine is not None:
                snap = room.snapshot(pid)
                if room.engine.state.game_winner and room.final_report_cache is not None:
                    snap["final_report"] = dict(room.final_report_cache)
                await _send_ws_json(
                    peer_writer,
                    {
                        "type": "state_snapshot",
                        "state": snap,
                        "my_player_id": pid,
                        "room_id": room.room_id,
                        "reconnect_token": room.issue_reconnect_token(pid),
                        "is_room_host": (pid == room.host_player_id),
                    },
                )
            elif msg_type == "lobby_state":
                await _send_ws_json(
                    peer_writer,
                    {"type": "lobby_state", "lobby": room.to_lobby_dict(pid)},
                )
        except (ConnectionResetError, BrokenPipeError, OSError):
            _GLOBAL_ROOMS.remove_client(room, peer_writer)

    await asyncio.gather(*(_send_one(w, pid) for w, pid in peers))


async def _broadcast_spectators(
    host_session: ClientSession,
    msg_type: str,
    shared_payload: dict | None = None,
) -> None:
    specs = list(host_session._spectators)
    if not specs:
        return
    shared_frame: bytes | None = (
        encode_ws_frame(0x1, json.dumps(shared_payload).encode("utf-8"))
        if shared_payload is not None
        else None
    )

    async def _send_one(spec: ClientSession) -> None:
        w = spec._writer
        if w is None or w.is_closing():
            spec._stop_spectating()
            return
        try:
            if shared_frame is not None:
                await _send_ws_frame(w, shared_frame)
            elif msg_type == "state_snapshot" and host_session.engine is not None:
                await _send_ws_json(w, spec._spectator_snapshot_reply(host_session))
        except (ConnectionResetError, BrokenPipeError, OSError):
            spec._stop_spectating()

    await asyncio.gather(*(_send_one(s) for s in specs))


async def _notify_spectators_ended(
    spectators: list[ClientSession],
    message: str = "房主已离开或开始了新对局，观战已结束。",
) -> None:
    if not spectators:
        return
    frame = encode_ws_frame(
        0x1,
        json.dumps({"type": "spectate_ended", "message": message}).encode("utf-8"),
    )

    async def _send_one(spec: ClientSession) -> None:
        w = spec._writer
        if w is None or w.is_closing():
            return
        try:
            await _send_ws_frame(w, frame)
        except (ConnectionResetError, BrokenPipeError, OSError):
            pass

    await asyncio.gather(*(_send_one(s) for s in spectators))


_WS_KEEPALIVE_INTERVAL_SEC = 25.0


async def _ws_keepalive_loop(writer: asyncio.StreamWriter) -> None:
    try:
        while not writer.is_closing():
            await asyncio.sleep(_WS_KEEPALIVE_INTERVAL_SEC)
            if writer.is_closing():
                break
            await _send_ws_frame(writer, encode_ws_frame(0x9, b"hb"))
    except (asyncio.CancelledError, ConnectionResetError, BrokenPipeError, OSError):
        pass


async def _handle_client(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> None:
    sock = writer.get_extra_info("socket")
    if sock is not None:
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
    conn_player_id = f"player_{secrets.token_hex(4)}"
    session = ClientSession(player_id=conn_player_id, room_manager=_GLOBAL_ROOMS, writer=writer)
    keepalive_task: asyncio.Task | None = None
    try:
        if not await _perform_handshake(reader, writer, session):
            return
        _ACTIVE_SESSIONS.add(session)
        keepalive_task = asyncio.create_task(_ws_keepalive_loop(writer))

        fragments = bytearray()
        while True:
            try:
                opcode_info = await read_ws_frame(reader)
            except ValueError as exc:
                await _send_ws_json(writer, {"type": "error", "code": "invalid_frame", "message": str(exc)})
                await _send_ws_frame(writer, encode_ws_frame(0x8, b""))
                break
            if opcode_info is None:
                break
            fin, opcode, payload = opcode_info
            if opcode == 0x8:  # Close
                await _send_ws_frame(writer, encode_ws_frame(0x8, b""))
                break
            if opcode == 0x9:  # Ping
                await _send_ws_frame(writer, encode_ws_frame(0xA, payload))
                continue
            if opcode == 0xA:  # Pong
                continue

            if opcode in (0x1, 0x0):
                if len(fragments) + len(payload) > _MAX_WS_PAYLOAD_BYTES:
                    fragments.clear()
                    await _send_ws_json(
                        writer,
                        {"type": "error", "code": "invalid_frame", "message": "WebSocket message exceeds maximum allowed size."},
                    )
                    await _send_ws_frame(writer, encode_ws_frame(0x8, b""))
                    break
                fragments.extend(payload)
                if not fin:
                    continue
                try:
                    message = json.loads(fragments.decode("utf-8"))
                    fragments.clear()
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    fragments.clear()
                    await _send_ws_json(writer, {"type": "error", "code": "invalid_json", "message": str(exc)})
                    continue

                prev_room = session.room
                try:
                    reply = session.handle_message(message)
                except PermissionError as exc:
                    await _send_ws_json(writer, {"type": "error", "code": "permission_denied", "message": str(exc)})
                    continue
                except ValueError as exc:
                    await _send_ws_json(writer, {"type": "error", "code": "invalid_request", "message": str(exc)})
                    continue
                except Exception as exc:
                    await _send_ws_json(writer, {"type": "error", "code": "internal_error", "message": f"{type(exc).__name__}: {exc}"})
                    continue

                rtype = reply.get("type")
                ended_specs = session._ended_spectators_to_notify[:]
                session._ended_spectators_to_notify.clear()
                if ended_specs:
                    await _notify_spectators_ended(ended_specs)
                if prev_room is not None and prev_room is not session.room and prev_room.clients:
                    await _broadcast_room(prev_room, "state_snapshot" if prev_room.engine else "lobby_state")
                if rtype in ("combat_session_update", "production_assignment_update", "units_update") and session.room is not None:
                    await _broadcast_room(session.room, rtype, shared_payload=reply)
                elif rtype in ("state_snapshot", "lobby_state") and session.room is not None:
                    await _broadcast_room(session.room, rtype, cached_sender=(writer, reply))
                elif rtype == "left_room" and prev_room is not None:
                    await _send_ws_json(writer, reply)
                else:
                    await _send_ws_json(writer, reply)
                    if session.room is None and session.solo_ai and session._spectators:
                        if rtype in ("combat_session_update", "production_assignment_update", "units_update"):
                            await _broadcast_spectators(session, rtype, shared_payload=reply)
                        elif rtype == "state_snapshot":
                            await _broadcast_spectators(session, "state_snapshot")
    except (asyncio.IncompleteReadError, ConnectionError):
        pass
    finally:
        _ACTIVE_SESSIONS.discard(session)
        session._stop_spectating()
        session._detach_spectators(
            notify=not (session.engine is not None and session.engine.state.game_winner)
        )
        ended_specs = session._ended_spectators_to_notify[:]
        session._ended_spectators_to_notify.clear()
        if ended_specs:
            await _notify_spectators_ended(ended_specs, "房主已断开连接，观战已结束。")
        session.finalize_match(reason="player_left")
        session.cancel_ai()
        if keepalive_task is not None:
            keepalive_task.cancel()
        old_room = session._leave_current_room(reconnecting=True)
        if old_room is not None and old_room.clients:
            await _broadcast_room(old_room, "state_snapshot" if old_room.engine else "lobby_state")
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass


async def start_ws_server(host: str = "127.0.0.1", port: int = 8765) -> asyncio.Server:
    return await asyncio.start_server(_handle_client, host, port)
