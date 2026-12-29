"""Persistent match history and final battle report builder for the online hall."""

from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
from uuid import UUID

from .ai import llm_client
from .ai.io_log import _lock_for, _replace_text
from .game.movement import ALLIED_COUNTRIES, AXIS_COUNTRIES
from .game.state import MatchState
from .game.replay import build_replay


MAX_HISTORY_RECORDS = 100
MAX_BATTLE_HIGHLIGHTS = 40


def history_path() -> Path:
    return llm_client.CONFIG_PATH.parent / "logs" / "match_history.json"


def _iso_from_ts(ts: float | None) -> str:
    if ts is None:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")


def _load_records(path: Path) -> list[dict]:
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if isinstance(raw, dict) and isinstance(raw.get("matches"), list):
        return [item for item in raw["matches"] if isinstance(item, dict)]
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    return []


def _save_records(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 1,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "matches": records[:MAX_HISTORY_RECORDS],
    }
    _replace_text(path, json.dumps(payload, ensure_ascii=False, indent=2))


def _sanitize_match_id(match_id: str) -> str:
    try:
        return UUID(str(match_id)).hex
    except (ValueError, TypeError, AttributeError):
        clean = "".join(ch for ch in str(match_id) if ch.isalnum() or ch in ("-", "_"))
        return clean[:64]


def build_match_report(
    state: MatchState,
    *,
    mode: str,
    players_by_country: dict[str, dict] | None = None,
    ai_mode: str = "",
    started_at: float | None = None,
    finished_at: float | None = None,
    usage: dict | None = None,
    review: dict | None = None,
    game_version: str = "",
) -> dict:
    """Build a self-contained final battle report dictionary for settlement UI & hall history."""
    now_ts = finished_at if finished_at is not None else datetime.now(timezone.utc).timestamp()
    start_ts = started_at if started_at is not None else now_ts
    duration_sec = max(0, int(round(now_ts - start_ts)))

    totals_by_country: dict[str, Counter] = {cid: Counter() for cid in state.countries}
    for (owner, _), unit in state.units.items():
        if owner in totals_by_country:
            totals_by_country[owner].update(unit.strength)

    players_map = players_by_country or {}
    nations: dict[str, dict] = {}
    players_list: list[dict] = []
    side_totals = {
        "axis": {"tiles": 0, "vp": 0, "capitals": 0, "units": 0},
        "allies": {"tiles": 0, "vp": 0, "capitals": 0, "units": 0},
    }

    for cid, country in state.countries.items():
        side = "axis" if cid in AXIS_COUNTRIES else ("allies" if cid in ALLIED_COUNTRIES else "neutral")
        tiles = [state.tiles[tid] for tid in country.tile_ids if tid in state.tiles]
        capitals = sum(1 for t in tiles if t.is_capital)
        vp_total = sum(t.victory_points for t in tiles)
        troop_counts = {k: int(v) for k, v in sorted(totals_by_country[cid].items()) if v > 0}
        unit_total = sum(troop_counts.values())

        pinfo = players_map.get(cid) or {}
        is_ai = bool(pinfo.get("is_ai", country.player_id.startswith("ai_")))
        p_name = str(pinfo.get("player_name") or "").strip()
        if not p_name:
            if is_ai:
                if ai_mode == "deepseek":
                    p_name = "DeepSeek AI"
                elif ai_mode == "gemini_cli":
                    p_name = "Gemini AI"
                elif ai_mode == "offline":
                    p_name = "离线 AI"
                else:
                    p_name = "AI"
            else:
                p_name = "玩家"

        nation_entry = {
            "country_id": cid,
            "side": side,
            "player_name": p_name,
            "is_ai": is_ai,
            "tiles": len(tiles),
            "vp": vp_total,
            "capitals": capitals,
            "total_units": unit_total,
            "units_by_troop": troop_counts,
            "status": country.status.value,
            "stress": country.stress,
            "pressure_limit": country.pressure_limit,
            "medals": country.medals,
            "is_collapsed": country.is_collapsed,
            "stockpile": asdict(country.stockpile),
        }
        nations[cid] = nation_entry
        players_list.append({
            "country_id": cid,
            "side": side,
            "player_name": p_name,
            "is_ai": is_ai,
        })
        if side in side_totals:
            side_totals[side]["tiles"] += len(tiles)
            side_totals[side]["vp"] += vp_total
            side_totals[side]["capitals"] += capitals
            side_totals[side]["units"] += unit_total

    casualty_by_round: dict[str, dict[str, int]] = {}
    for rnd_k, vals in state.casualty_history.items():
        if isinstance(vals, dict):
            casualty_by_round[str(rnd_k)] = {
                "axis": int(vals.get("axis", 0)),
                "allies": int(vals.get("allies", 0)),
            }
    if state.round_casualties:
        cur_totals = state.casualty_totals()
        casualty_by_round[str(state.round_state.round_number)] = {
            "axis": int(cur_totals.get("axis", 0)),
            "allies": int(cur_totals.get("allies", 0)),
        }
    total_casualties = {
        "axis": sum(v["axis"] for v in casualty_by_round.values()),
        "allies": sum(v["allies"] for v in casualty_by_round.values()),
    }

    def _copy_nested_counts(raw_map) -> dict[str, dict[str, int]]:
        if not isinstance(raw_map, dict):
            return {}
        out: dict[str, dict[str, int]] = {}
        for c_k, t_map in raw_map.items():
            if not isinstance(t_map, dict):
                continue
            cleaned = {str(tk): int(tv) for tk, tv in t_map.items() if int(tv) > 0}
            if cleaned:
                out[str(c_k)] = cleaned
        return out

    highlights: list[dict] = []
    for entry in state.battle_reports[-MAX_BATTLE_HIGHLIGHTS:]:
        if not isinstance(entry, dict):
            continue
        hl: dict = {
            "round": int(entry.get("round", 0)),
            "tile_id": str(entry.get("tile_id", "")),
            "stage": str(entry.get("stage", "")),
            "participants": [str(c) for c in (entry.get("participants") or [])],
            "summary": str(entry.get("summary", ""))[:240],
        }
        part_u = _copy_nested_counts(entry.get("participating_units"))
        if part_u:
            hl["participating_units"] = part_u
        if isinstance(entry.get("combat_casualties"), dict):
            hl["combat_casualties"] = _copy_nested_counts(entry.get("combat_casualties"))
        elif isinstance(entry.get("casualties"), dict):
            hl["casualties"] = _copy_nested_counts(entry.get("casualties"))
        if isinstance(entry.get("remaining_units"), dict):
            hl["remaining_units"] = _copy_nested_counts(entry.get("remaining_units"))
        bomb_cas = _copy_nested_counts(entry.get("bomb_casualties"))
        if bomb_cas:
            hl["bomb_casualties"] = bomb_cas
        bomb_res = _copy_nested_counts(entry.get("bomb_resource_losses"))
        if bomb_res:
            hl["bomb_resource_losses"] = bomb_res
        bomb_exc = _copy_nested_counts(entry.get("bomb_excess_casualties"))
        if bomb_exc:
            hl["bomb_excess_casualties"] = bomb_exc
        if entry.get("captured_by"):
            hl["captured_by"] = str(entry["captured_by"])
        raw_medals = entry.get("medals_awarded")
        if isinstance(raw_medals, dict):
            medals = {str(mk): int(mv) for mk, mv in raw_medals.items() if int(mv) > 0}
            if medals:
                hl["medals_awarded"] = medals
        highlights.append(hl)

    safe_usage = None
    if isinstance(usage, dict):
        safe_usage = {
            k: usage[k]
            for k in ("requests", "blocked", "ms", "cost_yuan")
            if k in usage and usage[k] is not None
        }

    safe_review = None
    if isinstance(review, dict):
        safe_review = {
            "match_summary": str(review.get("match_summary", "")).strip(),
            "good_plays": [str(x).strip() for x in (review.get("good_plays") or []) if str(x).strip()][:4],
            "mistakes": [str(x).strip() for x in (review.get("mistakes") or []) if str(x).strip()][:4],
        }

    return {
        "schema_version": 1,
        "match_id": _sanitize_match_id(state.match_id),
        "mode": mode,
        "ai_mode": ai_mode,
        "scenario_id": state.scenario_id,
        "game_version": game_version,
        "round_number": state.round_state.round_number,
        "phase": state.round_state.phase.name,
        "winner": state.game_winner or "",
        "game_over_reason": state.game_over_reason or "",
        "started_at": _iso_from_ts(start_ts),
        "finished_at": _iso_from_ts(now_ts),
        "duration_sec": duration_sec,
        "players": players_list,
        "nations": nations,
        "side_totals": side_totals,
        "casualty_totals": casualty_by_round,
        "total_casualties": total_casualties,
        "battle_count": len(state.battle_reports),
        "battle_highlights": highlights,
        "replay": build_replay(state),
        "ai_usage": safe_usage,
        "ai_review": safe_review,
    }


def summarize_match_report(report: dict) -> dict:
    """Compact summary item for the hall's recent finished match list."""
    return {
        "match_id": str(report.get("match_id", "")),
        "mode": str(report.get("mode", "")),
        "ai_mode": str(report.get("ai_mode", "")),
        "scenario_id": str(report.get("scenario_id", "")),
        "round_number": int(report.get("round_number", 1)),
        "winner": str(report.get("winner", "")),
        "game_over_reason": str(report.get("game_over_reason", "")),
        "finished_at": str(report.get("finished_at", "")),
        "duration_sec": int(report.get("duration_sec", 0)),
        "players": list(report.get("players") or []),
        "total_casualties": dict(report.get("total_casualties") or {}),
        "battle_count": int(report.get("battle_count", 0)),
        "has_review": bool(report.get("ai_review")),
    }


def record_finished_match(report: dict) -> bool:
    """Persist a completed match report (only when winner is set)."""
    if not isinstance(report, dict) or not report.get("winner"):
        return False
    mid = _sanitize_match_id(str(report.get("match_id", "")))
    if not mid:
        return False
    path = history_path()
    try:
        with _lock_for(path):
            records = _load_records(path)
            existing_idx = next((i for i, r in enumerate(records) if r.get("match_id") == mid), None)
            if existing_idx is not None:
                # Preserve attached AI review if already present.
                if records[existing_idx].get("ai_review") and not report.get("ai_review"):
                    report = dict(report, ai_review=records[existing_idx]["ai_review"])
                records.pop(existing_idx)
            records.insert(0, report)
            _save_records(path, records)
        return True
    except OSError:
        logging.getLogger(__name__).warning("Cannot persist match history")
        return False


def attach_match_review(match_id: str, review: dict | None) -> bool:
    """Attach an asynchronous DeepSeek post-match review onto an existing history record."""
    if not isinstance(review, dict):
        return False
    mid = _sanitize_match_id(match_id)
    if not mid:
        return False
    safe_review = {
        "match_summary": str(review.get("match_summary", "")).strip(),
        "good_plays": [str(x).strip() for x in (review.get("good_plays") or []) if str(x).strip()][:4],
        "mistakes": [str(x).strip() for x in (review.get("mistakes") or []) if str(x).strip()][:4],
    }
    if not safe_review["match_summary"] and not safe_review["good_plays"] and not safe_review["mistakes"]:
        return False
    path = history_path()
    try:
        with _lock_for(path):
            records = _load_records(path)
            updated = False
            for rec in records:
                if rec.get("match_id") == mid:
                    rec["ai_review"] = safe_review
                    updated = True
                    break
            if updated:
                _save_records(path, records)
            return updated
    except OSError:
        return False


def list_match_summaries(limit: int = 50) -> list[dict]:
    path = history_path()
    with _lock_for(path):
        records = _load_records(path)
    return [summarize_match_report(rec) for rec in records[:max(1, limit)]]


def get_match_report(match_id: str) -> dict | None:
    mid = _sanitize_match_id(match_id)
    if not mid:
        return None
    path = history_path()
    with _lock_for(path):
        records = _load_records(path)
    for rec in records:
        if rec.get("match_id") == mid:
            return dict(rec)
    return None
