"""Local-only AI decision traces. Never serialize settings or HTTP envelopes."""

import asyncio
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
from functools import lru_cache, partial
import hashlib
import json
import logging
from pathlib import Path
from tempfile import NamedTemporaryFile
import threading
from time import monotonic
from uuid import uuid4, UUID

from . import llm_client
from .billing import tokens
from .report import markdown_report
from ..game.movement import AXIS_COUNTRIES
from ..game.production import UNIT_PRODUCTION_COSTS


_PATH_LOCKS_GUARD = threading.Lock()
_PATH_LOCKS: dict[Path, threading.Lock] = {}


def _lock_for(path: Path) -> threading.Lock:
    resolved = path.resolve()
    with _PATH_LOCKS_GUARD:
        lock = _PATH_LOCKS.get(resolved)
        if lock is None:
            lock = threading.Lock()
            _PATH_LOCKS[resolved] = lock
        return lock


def _append_record(path: Path, row: dict):
    with _lock_for(path):
        try:
            records = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            records = []
        if not isinstance(records, list):
            raise ValueError("Expected an AI log array")
        records.append(row)
        # Keep the last complete array readable until the new one is ready.
        text = json.dumps(records, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        _replace_text(path, text)
        _replace_text(path.with_suffix(".md"), markdown_report(records))


def _replace_text(path: Path, text: str):
    stream = NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(text.encode("utf-8", errors="backslashreplace"))
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


class DecisionLog:
    def __init__(self, state, cid, source):
        self.started = monotonic()
        self.meta = dict(match_id=state.match_id, round=state.round_state.round_number,
                         phase=state.round_state.phase.name, country=cid, source=source,
                         decision_id=uuid4().hex)

    def write(self, event, **fields):
        try:
            # A restored match ID is untrusted. Never use it as a path component.
            name = UUID(self.meta["match_id"]).hex + ".json"
            folder = llm_client.CONFIG_PATH.parent / "logs" / "ai"
            row = dict(time=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                       event=event, **self.meta, **fields)
            folder.mkdir(parents=True, exist_ok=True)
            _append_record(folder / name, row)
        except (OSError, ValueError, TypeError, AttributeError, RecursionError, LookupError):
            logging.getLogger(__name__).warning("Cannot write local AI decision log")

    async def write_async(self, event, **fields):
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, partial(self.write, event, **fields))

    def result(self, status, details, answer, usage, selected, key):
        content = details.get("content")
        if content is None and isinstance(answer, dict):
            content = json.dumps(answer, ensure_ascii=False)
        reasoning = details.get("reasoning_content")
        if key:
            if content is not None:
                content = content.replace(key, "[REDACTED]")
            if reasoning is not None:
                reasoning = reasoning.replace(key, "[REDACTED]")
            if selected:
                for field in ("reserve_reason", "plan_note"):
                    if isinstance(selected.get(field), str):
                        selected = dict(selected, **{field: selected[field].replace(key, "[REDACTED]")})
        counts = tokens(usage)
        self.write("output", status=status, content=content, reasoning_content=reasoning, selected=selected,
                   finish_reason=details.get("finish_reason"),
                   tokens=dict(zip(("hit", "miss", "output", "reasoning"), counts)) if counts else None,
                   ms=round((monotonic() - self.started) * 1000))

    async def result_async(self, status, details, answer, usage, selected, key):
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self.result, status, details, answer, usage, selected, key)


@lru_cache(maxsize=1)
def _rules_hash() -> str:
    h = hashlib.sha256()
    root = Path(__file__).with_name("rules")
    for p in sorted(root.glob("*.md")):
        h.update(p.name.encode("utf-8"))
        h.update(b"\0")
        h.update(p.read_bytes())
    return h.hexdigest()[:12]


@lru_cache(maxsize=1)
def _unit_costs_hash() -> str:
    raw = json.dumps(
        {k: asdict(v) for k, v in sorted(UNIT_PRODUCTION_COSTS.items())},
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def write_match_summary(
    state,
    *,
    human_country: str,
    ai_country: str,
    ai_mode: str,
    end_reason: str,
    ai_memory: dict | None = None,
    usage: dict | None = None,
    game_version: str = "",
) -> bool:
    try:
        name = UUID(state.match_id).hex + ".json"
        folder = llm_client.CONFIG_PATH.parent / "logs" / "ai"
        totals: dict[str, Counter] = {cid: Counter() for cid in state.countries}
        for (owner, _), unit in state.units.items():
            if owner in totals:
                totals[owner].update(unit.strength)
        nations = {}
        scores = {}
        for cid, country in state.countries.items():
            tiles = [state.tiles[tid] for tid in country.tile_ids if tid in state.tiles]
            capitals = sum(1 for t in tiles if t.is_capital)
            vp_total = sum(t.victory_points for t in tiles)
            unit_total = sum(totals[cid].values())
            nations[cid] = {
                "tiles": len(tiles),
                "vp": vp_total,
                "capitals": capitals,
                "total_units": unit_total,
                "units_by_troop": {k: v for k, v in sorted(totals[cid].items()) if v},
                "status": country.status.value,
                "stress": country.stress,
                "pressure_limit": country.pressure_limit,
                "medals": country.medals,
                "stockpile": asdict(country.stockpile),
            }
            scores[cid] = capitals * 20 + unit_total * 2 + vp_total - country.stress * 2

        winner = state.game_winner or None
        ai_side = "axis" if ai_country in AXIS_COUNTRIES else "allies"
        if winner == "draw":
            ai_outcome = "draw"
        elif winner:
            ai_outcome = "win" if winner == ai_side else "loss"
        else:
            ai_outcome = "incomplete_leave"

        estimated_leader = None
        if winner is None and human_country in scores and ai_country in scores:
            diff = scores[ai_country] - scores[human_country]
            if diff > 3:
                estimated_leader = ai_country
            elif diff < -3:
                estimated_leader = human_country
            else:
                estimated_leader = "even"

        safe_usage = None
        if isinstance(usage, dict):
            safe_usage = {
                k: usage[k] for k in ("requests", "blocked", "hit", "miss", "output", "reasoning", "ms", "cost_yuan")
                if k in usage
            }

        row = {
            "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "event": "match_summary",
            "match_id": state.match_id,
            "scenario": state.scenario_id,
            "game_version": game_version,
            "rules_hash": _rules_hash(),
            "unit_costs_hash": _unit_costs_hash(),
            "human_country": human_country,
            "ai_country": ai_country,
            "ai_mode": ai_mode,
            "round": state.round_state.round_number,
            "phase": state.round_state.phase.name,
            "end_reason": end_reason,
            "winner": winner,
            "ai_outcome": ai_outcome,
            "estimated_leader": estimated_leader,
            "nations": nations,
            "ai_memory": dict(ai_memory) if ai_memory else {},
            "usage": safe_usage,
        }
        folder.mkdir(parents=True, exist_ok=True)
        _append_record(folder / name, row)
        return True
    except (OSError, ValueError, TypeError, AttributeError, RecursionError, LookupError):
        logging.getLogger(__name__).warning("Cannot write local AI match summary")
        return False


def write_match_review(
    *,
    match_id: str,
    scenario: str,
    ai_country: str,
    round_number: int,
    ai_outcome: str,
    end_reason: str,
    status: str,
    model: str = "",
    review: dict | None = None,
    added_lessons: list[dict] | None = None,
    dropped_lesson_ids: list[str] | None = None,
    added_tendencies: list[dict] | None = None,
    dropped_tendency_ids: list[str] | None = None,
    player_profile_id: str | None = None,
    usage: dict | None = None,
    ms: int = 0,
    finish_reason: str | None = None,
) -> bool:
    try:
        name = UUID(match_id).hex + ".json"
        folder = llm_client.CONFIG_PATH.parent / "logs" / "ai"
        counts = tokens(usage)
        row = {
            "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "event": "match_review",
            "match_id": match_id,
            "scenario": scenario,
            "country": ai_country,
            "round": round_number,
            "ai_outcome": ai_outcome,
            "end_reason": end_reason,
            "status": status,
            "model": model,
            "finish_reason": finish_reason,
            "tokens": dict(zip(("hit", "miss", "output", "reasoning"), counts)) if counts else None,
            "ms": ms,
            "review": review,
            "added_lessons": added_lessons or [],
            "dropped_lesson_ids": dropped_lesson_ids or [],
            "added_tendencies": added_tendencies or [],
            "dropped_tendency_ids": dropped_tendency_ids or [],
            "player_profile_id": player_profile_id or "",
        }
        folder.mkdir(parents=True, exist_ok=True)
        _append_record(folder / name, row)
        return True
    except (OSError, ValueError, TypeError, AttributeError, RecursionError, LookupError):
        logging.getLogger(__name__).warning("Cannot write local AI match review")
        return False
