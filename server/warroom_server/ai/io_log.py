"""Local-only AI decision traces. Never serialize settings or HTTP envelopes."""

import asyncio
from datetime import datetime, timezone
from functools import partial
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
            if selected and "reserve_reason" in selected:
                selected = dict(selected, reserve_reason=selected["reserve_reason"].replace(key, "[REDACTED]"))
        counts = tokens(usage)
        self.write("output", status=status, content=content, reasoning_content=reasoning, selected=selected,
                   finish_reason=details.get("finish_reason"),
                   tokens=dict(zip(("hit", "miss", "output", "reasoning"), counts)) if counts else None,
                   ms=round((monotonic() - self.started) * 1000))

    async def result_async(self, status, details, answer, usage, selected, key):
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self.result, status, details, answer, usage, selected, key)
