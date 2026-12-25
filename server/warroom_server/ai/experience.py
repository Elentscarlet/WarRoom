"""Post-match AI experience reflection and cross-match lesson store."""

from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
from functools import lru_cache
import json
import logging
from pathlib import Path
import re
from uuid import UUID

from . import llm_client
from .io_log import _lock_for, _replace_text, _rules_hash, _unit_costs_hash
from ..game.combat_session import LAND_SLOTS, MAX_DICE_PER_STAGE, OCEAN_SLOTS
from ..game.morale import CASUALTY_POINTS
from ..game.movement import AXIS_COUNTRIES
from ..game.production import UNIT_PRODUCTION_COSTS


VALID_TAGS = ("planning", "production", "combat", "economy")
_PHASE_TAGS = {
    "PLANNING": ("planning", "economy"),
    "PRODUCTION": ("production", "economy"),
    "COMBAT": ("combat",),
}

MAX_LESSONS_PER_BUCKET = 10
MAX_NEW_LESSONS_PER_MATCH = 3
MAX_TENDENCIES_PER_BUCKET = 5
MAX_NEW_TENDENCIES_PER_MATCH = 2
MAX_TENDENCY_CHARS = 80
MAX_PLAYER_ALIASES = 20
MAX_RECENT_REVIEWS = 20
MAX_REVIEWED_MATCHES = 200
MAX_SUMMARY_CHARS = 160
MAX_ITEM_CHARS = 80
MAX_RULE_CHARS = 80
MAX_LIST_ITEMS = 4
MAX_DECISION_TIMELINE = 24
MAX_BATTLES_IN_DIGEST = 20

_REVIEW_SYSTEM_PROMPT = """## 任务：战后对局经验复盘
你刚作为 `ai_country` 结束了一局《War Room》对局（可能是正常分出胜负，或玩家在中后期离场）。
请仅根据输入的本局客观记录（最终态势、战斗简报、双方竞价与造兵、人类玩家活动、己方决策序列），提炼两类可复用经验：
1. 通用实战经验（`lessons`，适用于同剧本同国家的所有未来对局）；
2. 人类对手习惯与反制要点（`opponent_tendencies`，仅针对当前人类玩家画像）。

只返回合法 JSON，不要附带说明或代码块，格式如下：
{"match_summary":"1-2句总结本局胜负或局势转折的关键原因（不超过120字）","mistakes":["本局具体失误（每条不超过60字）"],"good_plays":["本局有效打法（每条不超过60字）"],"lessons":[{"tag":"planning","rule":"可复用的简明战术经验（不超过60字）"}],"drop_ids":["可选：已被新经验替代或不再适用的旧经验id"],"opponent_tendencies":["可选：该人类对手的打法习惯与反制要点（不超过60字）"],"drop_tendency_ids":["可选：已被新判断替代或不再准确的旧对手倾向id"]}

要求：
1. `tag` 只能取 `planning`（战略规划/竞价/调兵）、`production`（生产配比/工厂布局/减压）、`combat`（战斗姿态分配）、`economy`（资源与节奏统筹）之一。
2. `lessons` 最多 3 条；每条必须通用、可执行，不要写死某局偶发的部队编号或单次掷骰运气，不得违背游戏规则。
3. 先对照 `existing_lessons`：不要重复已有经验；若新经验能合并或替代某条旧经验，请把旧经验的 `id` 填入 `drop_ids`。
4. 当 `track_opponent_tendencies` 为 `true` 且本局人类对手行为有明确样本时，在 `opponent_tendencies` 中提炼 0-2 条该玩家的真实习惯与针对性反制（如竞价激进/保守、造兵偏好、主攻方向、空军/防空倾向），对照 `existing_opponent_tendencies` 去重，若旧条不准确或被合并则将其 `id` 填入 `drop_tendency_ids`；否则将 `opponent_tendencies` 设为 `[]`。
5. 如果本局过早结束（例如第1轮即投降、几乎无交战或信息不足），请将 `lessons` 和 `opponent_tendencies` 均设为 `[]`，不要硬凑。
6. **严格遵守上方《War Room》规则、战斗参数表（d12 骰面与受击面）及单位造价**，严禁套用现实军事或其他游戏常识，严禁虚构输入中不存在的战斗、地块或习惯。尤其注意：
   - 炮兵（`art`）为 3/12 蓝面易损且对地仅 2 骰，并非反坦或消耗装甲集群的主力（仅少量用于凑 3 兵种优势或防空），**严禁得出“多造炮兵/用炮兵消耗装甲集群”的错误结论**；
   - 防空只打击空军、不能打击装甲或步兵；陆军不可沿铁路攻入敌控地块；战略轰炸不伤地面部队；每轮先领经济收入、再规划竞价、最后生产；
   - `mistakes`、`good_plays`、`lessons`、`opponent_tendencies` 须前后自洽，不可前文批评某兵种暴露、后文又推荐该配比。"""


@lru_cache(maxsize=4)
def _review_system_prompt(scenario: str = "eastern_front") -> str:
    rules_root = Path(__file__).with_name("rules")

    def read(name: str) -> str:
        p = rules_root / f"{name}.md"
        return p.read_text(encoding="utf-8").strip() if p.exists() else ""

    stats = [
        "## 战斗参数",
        f"每方空战和地/海交战各最多 {MAX_DICE_PER_STAGE} 骰；同一战场同一兵种首行为默认姿态。",
    ]
    for label, slots in (("### 陆地战场", LAND_SLOTS), ("### 海域战场", OCEAN_SLOTS)):
        stats.append("")
        stats.append(label)
        stats.append("| 兵种 | 姿态 | 对空骰 | 轰炸/对地海 | 耐久 |")
        stats.append("|---|---|---:|---|---:|")
        for slot in slots:
            stats.append(
                f"| {slot['troop']} | {slot['stance']} | {slot['air']} | "
                f"{slot['surface_label']}{slot['surface']} | {slot['hp']} |"
            )
    stats.append("")
    stats.append("每枚伤亡分：" + json.dumps(CASUALTY_POINTS, separators=(",", ":")))
    costs = {troop: asdict(price) for troop, price in UNIT_PRODUCTION_COSTS.items()}
    costs_block = "## 单位造价 (unit_costs)\n" + json.dumps(costs, ensure_ascii=False, separators=(",", ":"))
    scenario_doc = read(scenario) or read("eastern_front")
    parts = [p for p in (read("core"), scenario_doc, read("battle"), "\n".join(stats), costs_block, _REVIEW_SYSTEM_PROMPT) if p]
    return "\n\n".join(parts)


def experience_path() -> Path:
    return llm_client.CONFIG_PATH.parent / "logs" / "ai" / "experience.json"


def _bucket_key(scenario: str, country: str) -> str:
    return f"{scenario}:{country}"


def _clean_text(value: str, limit: int, redact_key: str = "") -> str:
    text = re.sub(r"\s+", " ", value).strip()
    if redact_key:
        text = text.replace(redact_key, "[REDACTED]")
    return text[:limit].strip()


def _normalize_rule(text: str) -> str:
    return re.sub(r"[\s，。；、,.!！?？:：\"'“”‘’()（）\-]+", "", text).lower()


def _normalize_ip(raw: str | None) -> str:
    if not isinstance(raw, str):
        return ""
    text = raw.strip()
    if text.lower().startswith("::ffff:"):
        text = text[7:]
    return text[:64]


def _normalize_player_name(raw: str | None) -> str:
    if not isinstance(raw, str):
        return ""
    text = re.sub(r"\s+", " ", raw).strip()
    return text[:40]


def _profile_sort_key(pid: str) -> tuple[int, int, str]:
    m = re.fullmatch(r"P(\d+)", str(pid))
    if m:
        return (0, int(m.group(1)), pid)
    return (1, 0, str(pid))


def _find_matching_players(store: dict, ip: str, name: str) -> list[str]:
    players = store.get("players")
    if not isinstance(players, dict) or (not ip and not name):
        return []
    name_lower = name.lower()
    matched = []
    for pid, profile in players.items():
        if not isinstance(profile, dict):
            continue
        ips = profile.get("ips") or []
        names = profile.get("names") or []
        ip_hit = bool(ip and any(isinstance(x, str) and _normalize_ip(x) == ip for x in ips))
        name_hit = bool(
            name_lower and any(isinstance(x, str) and _normalize_player_name(x).lower() == name_lower for x in names)
        )
        if ip_hit or name_hit:
            matched.append(pid)
    matched.sort(key=_profile_sort_key)
    return matched


def _append_unique_ip(ips: list[str], ip: str) -> None:
    if not ip:
        return
    if ip not in ips:
        ips.append(ip)
    if len(ips) > MAX_PLAYER_ALIASES:
        del ips[:-MAX_PLAYER_ALIASES]


def _append_unique_name(names: list[str], name: str) -> None:
    if not name:
        return
    lower = name.lower()
    if not any(isinstance(n, str) and n.lower() == lower for n in names):
        names.append(name)
    if len(names) > MAX_PLAYER_ALIASES:
        del names[:-MAX_PLAYER_ALIASES]


def _next_tid_for_profile(profile: dict) -> int:
    next_tid = int(profile.get("next_tid") or 1)
    for items in (profile.get("tendencies") or {}).values():
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict):
                m = re.fullmatch(r"T(\d+)", str(item.get("id", "")))
                if m:
                    next_tid = max(next_tid, int(m.group(1)) + 1)
    return next_tid


def _merge_or_create_player(store: dict, ip: str, name: str, now: str) -> dict | None:
    if not ip and not name:
        return None
    players = store.setdefault("players", {})
    matches = _find_matching_players(store, ip, name)
    if not matches:
        next_pid = int(store.get("next_pid") or 1)
        for existing_pid in players:
            m = re.fullmatch(r"P(\d+)", str(existing_pid))
            if m:
                next_pid = max(next_pid, int(m.group(1)) + 1)
        pid = f"P{next_pid}"
        store["next_pid"] = next_pid + 1
        profile = {
            "id": pid,
            "ips": [ip] if ip else [],
            "names": [name] if name else [],
            "updated_at": now,
            "next_tid": 1,
            "stats_by_bucket": {},
            "tendencies": {},
        }
        players[pid] = profile
        return profile

    primary_id = matches[0]
    primary = players[primary_id]
    primary.setdefault("id", primary_id)
    primary_ips = [_normalize_ip(x) for x in (primary.get("ips") or []) if _normalize_ip(x)]
    primary_names = [_normalize_player_name(x) for x in (primary.get("names") or []) if _normalize_player_name(x)]
    primary["ips"] = []
    for x in primary_ips:
        _append_unique_ip(primary["ips"], x)
    primary["names"] = []
    for x in primary_names:
        _append_unique_name(primary["names"], x)
    primary.setdefault("stats_by_bucket", {})
    primary.setdefault("tendencies", {})
    next_tid = _next_tid_for_profile(primary)

    for other_id in matches[1:]:
        other = players.pop(other_id, None)
        if not isinstance(other, dict):
            continue
        for x in other.get("ips") or []:
            _append_unique_ip(primary["ips"], _normalize_ip(x))
        for x in other.get("names") or []:
            _append_unique_name(primary["names"], _normalize_player_name(x))
        for bkey, ostats in (other.get("stats_by_bucket") or {}).items():
            if not isinstance(ostats, dict):
                continue
            pstats = primary["stats_by_bucket"].setdefault(
                bkey, {"matches": 0, "wins": 0, "losses": 0, "draws": 0, "leaves": 0}
            )
            for field in ("matches", "wins", "losses", "draws", "leaves"):
                pstats[field] = int(pstats.get(field, 0)) + int(ostats.get(field, 0))
        for bkey, oitems in (other.get("tendencies") or {}).items():
            if not isinstance(oitems, list):
                continue
            pitems = primary["tendencies"].setdefault(bkey, [])
            used_ids = {str(it.get("id", "")) for it in pitems if isinstance(it, dict)}
            seen_norms = {_normalize_rule(str(it.get("rule", ""))) for it in pitems if isinstance(it, dict)}
            for it in oitems:
                if not isinstance(it, dict):
                    continue
                rule = str(it.get("rule", "")).strip()
                norm = _normalize_rule(rule)
                if not rule or not norm or norm in seen_norms:
                    continue
                seen_norms.add(norm)
                merged = dict(it)
                orig_tid = str(merged.get("id", "")).strip()
                tid = orig_tid
                if not tid or tid in used_ids:
                    tid = f"T{next_tid}"
                    next_tid += 1
                    merged["id"] = tid
                    if orig_tid:
                        merged["_alias_id"] = f"{other_id}:{orig_tid}"
                used_ids.add(tid)
                pitems.append(merged)
            pitems.sort(key=lambda item: str(item.get("updated_at", "")))
            if len(pitems) > MAX_TENDENCIES_PER_BUCKET:
                del pitems[:-MAX_TENDENCIES_PER_BUCKET]

    _append_unique_ip(primary["ips"], ip)
    _append_unique_name(primary["names"], name)
    primary["next_tid"] = max(next_tid, _next_tid_for_profile(primary))
    primary["updated_at"] = now
    return primary


def load_opponent_tendencies_raw(
    scenario: str,
    country: str,
    *,
    client_ip: str = "",
    player_name: str = "",
    unit_costs_hash: str | None = None,
) -> tuple[str, list[dict]]:
    ip = _normalize_ip(client_ip)
    name = _normalize_player_name(player_name)
    if not ip and not name:
        return "", []
    path = experience_path()
    with _lock_for(path):
        store = _load_store(path)
    matches = _find_matching_players(store, ip, name)
    if not matches:
        return "", []
    bkey = _bucket_key(scenario, country)
    costs_hash = unit_costs_hash or _unit_costs_hash()
    collected: list[tuple[str, dict]] = []
    seen_norms: set[str] = set()
    used_ids: set[str] = set()
    for pid in matches:
        profile = store.get("players", {}).get(pid)
        if not isinstance(profile, dict):
            continue
        raw_items = (profile.get("tendencies") or {}).get(bkey) or []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            if item.get("unit_costs_hash") and item["unit_costs_hash"] != costs_hash:
                continue
            tid = item.get("id")
            rule = item.get("rule")
            if not isinstance(tid, str) or not isinstance(rule, str) or not rule.strip():
                continue
            norm = _normalize_rule(rule)
            if not norm or norm in seen_norms:
                continue
            seen_norms.add(norm)
            key_id = tid if tid not in used_ids else f"{pid}:{tid}"
            used_ids.add(key_id)
            collected.append((str(item.get("updated_at", "")), {"id": key_id, "rule": rule.strip()}))
    collected.sort(key=lambda pair: pair[0])
    return matches[0], [item for _, item in collected[-MAX_TENDENCIES_PER_BUCKET:]]


def load_opponent_tendencies(
    scenario: str,
    country: str,
    *,
    client_ip: str = "",
    player_name: str = "",
    unit_costs_hash: str | None = None,
    limit: int = MAX_TENDENCIES_PER_BUCKET,
) -> list[str]:
    if limit <= 0:
        return []
    _pid, items = load_opponent_tendencies_raw(
        scenario,
        country,
        client_ip=client_ip,
        player_name=player_name,
        unit_costs_hash=unit_costs_hash,
    )
    return [item["rule"] for item in items[-limit:]]


def _load_store(path: Path) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("buckets"), dict):
            return raw
    except FileNotFoundError:
        pass
    except (OSError, ValueError, TypeError):
        logging.getLogger(__name__).warning("Cannot read AI experience store")
    return {"version": 1, "updated_at": "", "buckets": {}}


def load_bucket_lessons_raw(
    scenario: str,
    country: str,
    *,
    unit_costs_hash: str | None = None,
) -> list[dict]:
    path = experience_path()
    with _lock_for(path):
        store = _load_store(path)
    bucket = store.get("buckets", {}).get(_bucket_key(scenario, country))
    if not isinstance(bucket, dict):
        return []
    costs_hash = unit_costs_hash or _unit_costs_hash()
    result = []
    for item in bucket.get("lessons", []):
        if not isinstance(item, dict):
            continue
        if item.get("unit_costs_hash") and item["unit_costs_hash"] != costs_hash:
            continue
        lid = item.get("id")
        tag = item.get("tag")
        rule = item.get("rule")
        if isinstance(lid, str) and tag in VALID_TAGS and isinstance(rule, str) and rule.strip():
            result.append({"id": lid, "tag": tag, "rule": rule.strip()})
    return result


def load_lessons(
    scenario: str,
    country: str,
    *,
    phase: str | None = None,
    unit_costs_hash: str | None = None,
    limit: int = 8,
) -> list[str]:
    if limit <= 0:
        return []
    items = load_bucket_lessons_raw(scenario, country, unit_costs_hash=unit_costs_hash)
    if not items:
        return []
    allowed_tags = _PHASE_TAGS.get(phase.upper()) if isinstance(phase, str) else None
    if allowed_tags is not None:
        items = [item for item in items if item["tag"] in allowed_tags]
    return [f"[{item['tag']}] {item['rule']}" for item in items[-limit:]]


def read_match_log_records(match_id: str) -> list[dict]:
    try:
        name = UUID(match_id).hex + ".json"
        path = llm_client.CONFIG_PATH.parent / "logs" / "ai" / name
        with _lock_for(path):
            raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, list) else []
    except (OSError, ValueError, TypeError):
        return []


def _compact_decisions(records: list[dict]) -> list[dict]:
    timeline = []
    for row in records:
        if not isinstance(row, dict):
            continue
        event = row.get("event")
        if event not in ("output", "decision"):
            continue
        selected = row.get("selected")
        entry = {
            "round": row.get("round"),
            "phase": row.get("phase"),
            "source": row.get("source"),
            "status": row.get("status"),
        }
        if row.get("fallback_reason"):
            entry["fallback_reason"] = row["fallback_reason"]
        if isinstance(selected, dict):
            if selected.get("surrender"):
                entry["surrender"] = True
                if selected.get("plan_note"):
                    entry["plan_note"] = str(selected["plan_note"])[:80]
            elif "orders" in selected:
                entry["oil_bid"] = selected.get("oil_bid")
                entry["orders"] = [
                    f"{o.get('unit_id')}:{o.get('from_tile_id')}->{o.get('to_tile_id')}"
                    for o in (selected.get("orders") or [])[:12]
                    if isinstance(o, dict)
                ]
                if selected.get("reorg"):
                    entry["reorg_count"] = len(selected["reorg"])
                if selected.get("plan_note"):
                    entry["plan_note"] = str(selected["plan_note"])[:80]
            elif "stances" in selected:
                entry["tile_id"] = selected.get("tile_id")
                entry["stances"] = selected.get("stances")
            elif "allocations" in selected or "units" in selected:
                entry["allocations"] = selected.get("allocations", {})
                if selected.get("relief_count"):
                    entry["relief_count"] = selected["relief_count"]
                if selected.get("reserve_reason"):
                    entry["reserve_reason"] = str(selected["reserve_reason"])[:80]
        timeline.append(entry)
    return timeline[-MAX_DECISION_TIMELINE:]


def _compact_battles(battle_reports) -> list[dict]:
    battles = []
    for report in battle_reports or ():
        if not isinstance(report, dict):
            continue
        if report.get("stage") != "结算":
            continue
        item = {
            "round": report.get("round"),
            "tile_id": report.get("tile_id"),
            "participants": report.get("participants", []),
            "captured_by": report.get("captured_by"),
        }
        if report.get("combat_casualties"):
            item["combat_casualties"] = report["combat_casualties"]
        if report.get("bomb_casualties"):
            item["bomb_casualties"] = report["bomb_casualties"]
        battles.append(item)
    return battles[-MAX_BATTLES_IN_DIGEST:]


def _human_activity(state, human_country: str, ai_memory: dict | None, battles: list[dict]) -> dict:
    mem = ai_memory or {}
    bids = []
    for entry in mem.get("bids") or []:
        if isinstance(entry, dict) and human_country in entry:
            bids.append({"r": entry.get("r"), "oil": entry.get(human_country)})
    builds = list(mem.get("enemy_builds") or [])
    moves = []
    for item in getattr(state, "movement_log", ()) or ():
        if isinstance(item, dict) and item.get("country_id") == human_country:
            src = item.get("from_tile_id") or item.get("from") or ""
            dst = item.get("to_tile_id") or item.get("to") or ""
            if src or dst:
                moves.append(f"{src}->{dst}")
    for item in (getattr(state, "previous_operations", {}) or {}).get(human_country, []) or []:
        if isinstance(item, dict):
            dst = item.get("to_tile_id") or item.get("to") or ""
            st = item.get("status") or ""
            if dst:
                moves.append(f"->{dst}({st})" if st else f"->{dst}")
    captured = [
        {"round": b.get("round"), "tile_id": b.get("tile_id")}
        for b in battles
        if b.get("captured_by") == human_country
    ]
    return {
        "bids": bids[-6:],
        "builds": builds[-4:],
        "recent_moves": moves[-12:],
        "captured_tiles": captured[-8:],
    }


def build_match_digest(
    state,
    *,
    human_country: str,
    ai_country: str,
    ai_mode: str,
    end_reason: str,
    ai_memory: dict | None = None,
    log_records: list[dict] | None = None,
    client_ip: str = "",
    player_name: str = "",
) -> dict:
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

    casualties = {
        str(k): dict(v) for k, v in (state.casualty_history or {}).items()
    }
    if state.round_casualties:
        casualties[str(state.round_state.round_number)] = state.casualty_totals()

    existing_lessons = load_bucket_lessons_raw(
        state.scenario_id, ai_country, unit_costs_hash=_unit_costs_hash(),
    )
    track_player = bool(_normalize_ip(client_ip) or _normalize_player_name(player_name))
    _profile_id, existing_tendencies = load_opponent_tendencies_raw(
        state.scenario_id,
        ai_country,
        client_ip=client_ip,
        player_name=player_name,
        unit_costs_hash=_unit_costs_hash(),
    )
    battles = _compact_battles(state.battle_reports)

    digest = {
        "phase": "REVIEW",
        "scenario": state.scenario_id,
        "round": state.round_state.round_number,
        "end_phase": state.round_state.phase.name,
        "ai_country": ai_country,
        "human_country": human_country,
        "ai_mode": ai_mode,
        "winner": winner,
        "ai_outcome": ai_outcome,
        "end_reason": end_reason,
        "estimated_leader": estimated_leader,
        "final_nations": nations,
        "casualties_by_round": casualties,
        "battles": battles,
        "memory": dict(ai_memory) if ai_memory else {},
        "human_activity": _human_activity(state, human_country, ai_memory, battles),
        "ai_decisions": _compact_decisions(log_records or []),
        "existing_lessons": existing_lessons,
        "track_opponent_tendencies": track_player,
        "existing_opponent_tendencies": existing_tendencies,
    }
    return digest


def build_review_messages(digest: dict) -> list[dict]:
    scenario = str(digest.get("scenario") or "eastern_front")
    return [
        {"role": "system", "content": _review_system_prompt(scenario)},
        {"role": "user", "content": json.dumps(digest, ensure_ascii=False, separators=(",", ":"))},
    ]


def validate_review(
    answer,
    existing_ids: set[str] | None = None,
    existing_tendency_ids: set[str] | None = None,
    *,
    redact_key: str = "",
) -> dict:
    allowed_keys = {
        "match_summary",
        "mistakes",
        "good_plays",
        "lessons",
        "drop_ids",
        "opponent_tendencies",
        "drop_tendency_ids",
    }
    if not isinstance(answer, dict) or not {"match_summary", "lessons"} <= set(answer) <= allowed_keys:
        raise ValueError("Invalid match review structure")

    raw_summary = answer.get("match_summary")
    if not isinstance(raw_summary, str) or not raw_summary.strip():
        raise ValueError("Missing match_summary")
    summary = _clean_text(raw_summary, MAX_SUMMARY_CHARS, redact_key)

    def _clean_str_list(field_name: str) -> list[str]:
        raw = answer.get(field_name, [])
        if raw is None:
            return []
        if not isinstance(raw, list):
            raise ValueError(f"Invalid {field_name}")
        items = []
        seen = set()
        for entry in raw:
            if not isinstance(entry, str):
                raise ValueError(f"Invalid item in {field_name}")
            cleaned = _clean_text(entry, MAX_ITEM_CHARS, redact_key)
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                items.append(cleaned)
                if len(items) >= MAX_LIST_ITEMS:
                    break
        return items

    mistakes = _clean_str_list("mistakes")
    good_plays = _clean_str_list("good_plays")

    raw_lessons = answer.get("lessons")
    if not isinstance(raw_lessons, list):
        raise ValueError("Invalid lessons list")
    lessons = []
    seen_norm = set()
    for item in raw_lessons:
        if not isinstance(item, dict):
            raise ValueError("Invalid lesson entry")
        tag = item.get("tag")
        rule = item.get("rule")
        if tag not in VALID_TAGS or not isinstance(rule, str):
            raise ValueError("Invalid lesson tag or rule")
        cleaned_rule = _clean_text(rule, MAX_RULE_CHARS, redact_key)
        norm = _normalize_rule(cleaned_rule)
        if cleaned_rule and norm and norm not in seen_norm:
            seen_norm.add(norm)
            lessons.append({"tag": tag, "rule": cleaned_rule})
            if len(lessons) >= MAX_NEW_LESSONS_PER_MATCH:
                break

    raw_drops = answer.get("drop_ids", [])
    if raw_drops is None:
        raw_drops = []
    if not isinstance(raw_drops, list) or any(not isinstance(x, str) for x in raw_drops):
        raise ValueError("Invalid drop_ids")
    valid_existing = existing_ids or set()
    drop_ids = []
    for lid in raw_drops:
        clean_id = lid.strip()
        if clean_id in valid_existing and clean_id not in drop_ids:
            drop_ids.append(clean_id)

    raw_tendencies = answer.get("opponent_tendencies", [])
    if raw_tendencies is None:
        raw_tendencies = []
    if not isinstance(raw_tendencies, list):
        raise ValueError("Invalid opponent_tendencies")
    opponent_tendencies = []
    seen_tendency_norms = set()
    for entry in raw_tendencies:
        if not isinstance(entry, str):
            raise ValueError("Invalid item in opponent_tendencies")
        cleaned_t = _clean_text(entry, MAX_TENDENCY_CHARS, redact_key)
        norm_t = _normalize_rule(cleaned_t)
        if cleaned_t and norm_t and norm_t not in seen_tendency_norms:
            seen_tendency_norms.add(norm_t)
            opponent_tendencies.append(cleaned_t)
            if len(opponent_tendencies) >= MAX_NEW_TENDENCIES_PER_MATCH:
                break

    raw_drop_t = answer.get("drop_tendency_ids", [])
    if raw_drop_t is None:
        raw_drop_t = []
    if not isinstance(raw_drop_t, list) or any(not isinstance(x, str) for x in raw_drop_t):
        raise ValueError("Invalid drop_tendency_ids")
    valid_existing_t = existing_tendency_ids or set()
    drop_tendency_ids = []
    for tid in raw_drop_t:
        clean_tid = tid.strip()
        if clean_tid in valid_existing_t and clean_tid not in drop_tendency_ids:
            drop_tendency_ids.append(clean_tid)

    return {
        "match_summary": summary,
        "mistakes": mistakes,
        "good_plays": good_plays,
        "lessons": lessons,
        "drop_ids": drop_ids,
        "opponent_tendencies": opponent_tendencies,
        "drop_tendency_ids": drop_tendency_ids,
    }


def render_experience_markdown(store: dict) -> str:
    lines = ["# AI 跨局实战经验库"]
    updated = store.get("updated_at")
    if updated:
        try:
            ts = datetime.fromisoformat(updated).astimezone().strftime("%Y-%m-%d %H:%M:%S %z")
        except ValueError:
            ts = updated
        lines.append(f"最近更新：{ts}")
    buckets = store.get("buckets") or {}
    if not buckets:
        lines.append("\n暂未沉淀对局经验。")
        return "\n".join(lines) + "\n"

    tag_zh = {
        "planning": "战略规划",
        "production": "生产建设",
        "combat": "战斗姿态",
        "economy": "经济节奏",
    }
    outcome_zh = {
        "win": "AI 获胜",
        "loss": "玩家获胜",
        "draw": "平局",
        "incomplete_leave": "玩家离场",
    }

    for key in sorted(buckets):
        bucket = buckets[key]
        if not isinstance(bucket, dict):
            continue
        stats = bucket.get("stats") or {}
        lines.append("")
        lines.append(f"## {bucket.get('scenario', '')} · {bucket.get('country', '')}")
        lines.append(
            f"已复盘 **{stats.get('matches', 0)}** 局"
            f"（胜 {stats.get('wins', 0)} / 负 {stats.get('losses', 0)} / "
            f"平 {stats.get('draws', 0)} / 离场 {stats.get('leaves', 0)}）"
        )
        lessons = bucket.get("lessons") or []
        if lessons:
            lines += ["", "### 当前生效经验", "", "| ID | 领域 | 经验要点 | 来源对局 |", "|---|---|---|---|"]
            for item in lessons:
                tag = tag_zh.get(item.get("tag"), item.get("tag", ""))
                rule = str(item.get("rule", "")).replace("|", "\\|")
                src = str(item.get("source_match", ""))[:8]
                lines.append(f"| `{item.get('id', '')}` | {tag} | {rule} | `{src}` |")
        else:
            lines += ["", "当前无生效经验条目。"]

        recent = bucket.get("recent_reviews") or []
        if recent:
            lines += ["", "### 近期对局复盘"]
            for rev in reversed(recent[-10:]):
                oc = outcome_zh.get(rev.get("ai_outcome"), rev.get("ai_outcome", ""))
                mid = str(rev.get("match_id", ""))[:8]
                lines.append(
                    f"- **第 {rev.get('round', '?')} 轮 · {oc}** (`{mid}`)：{rev.get('match_summary', '')}"
                )

    players = store.get("players") or {}
    if isinstance(players, dict) and players:
        lines += ["", "## 人类玩家倾向画像"]
        for pid in sorted(players, key=_profile_sort_key):
            profile = players[pid]
            if not isinstance(profile, dict):
                continue
            names = [str(n) for n in (profile.get("names") or []) if str(n).strip()]
            ips = [str(x) for x in (profile.get("ips") or []) if str(x).strip()]
            lines.append("")
            lines.append(f"### 玩家档案 `{pid}`")
            meta_parts = []
            if names:
                meta_parts.append("关联 ID：" + "、".join(f"`{n}`" for n in names))
            if ips:
                meta_parts.append("关联 IP：" + "、".join(f"`{x}`" for x in ips))
            if meta_parts:
                lines.append(" | ".join(meta_parts))
            tendencies_map = profile.get("tendencies") or {}
            stats_map = profile.get("stats_by_bucket") or {}
            bkeys = sorted(set(tendencies_map) | set(stats_map))
            if not bkeys:
                lines.append("暂无倾向记录。")
                continue
            for bkey in bkeys:
                st = stats_map.get(bkey) or {}
                lines.append(
                    f"- **{bkey}**（共 {st.get('matches', 0)} 局：AI 胜 {st.get('wins', 0)} / 负 {st.get('losses', 0)} / 平 {st.get('draws', 0)} / 离场 {st.get('leaves', 0)}）"
                )
                t_items = tendencies_map.get(bkey) or []
                for t in t_items:
                    if not isinstance(t, dict):
                        continue
                    src = str(t.get("source_match", ""))[:8]
                    lines.append(f"  - `{t.get('id', '')}`：{t.get('rule', '')} (`{src}`)")
    return "\n".join(lines) + "\n"


def apply_review(
    *,
    match_id: str,
    scenario: str,
    country: str,
    round_number: int,
    ai_outcome: str,
    end_reason: str,
    review: dict,
    client_ip: str = "",
    player_name: str = "",
    rules_hash: str | None = None,
    unit_costs_hash: str | None = None,
) -> dict:
    path = experience_path()
    now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    r_hash = rules_hash or _rules_hash()
    c_hash = unit_costs_hash or _unit_costs_hash()

    with _lock_for(path):
        store = _load_store(path)
        buckets = store.setdefault("buckets", {})
        bkey = _bucket_key(scenario, country)
        bucket = buckets.get(bkey)
        if not isinstance(bucket, dict):
            bucket = {
                "scenario": scenario,
                "country": country,
                "unit_costs_hash": c_hash,
                "next_id": 1,
                "stats": {"matches": 0, "wins": 0, "losses": 0, "draws": 0, "leaves": 0},
                "reviewed_matches": [],
                "lessons": [],
                "recent_reviews": [],
            }
            buckets[bkey] = bucket

        reviewed = bucket.setdefault("reviewed_matches", [])
        if match_id in reviewed:
            return {
                "added": [],
                "dropped": [],
                "added_tendencies": [],
                "dropped_tendencies": [],
                "player_profile_id": "",
                "duplicate": True,
            }

        reviewed.append(match_id)
        if len(reviewed) > MAX_REVIEWED_MATCHES:
            del reviewed[:-MAX_REVIEWED_MATCHES]

        stats = bucket.setdefault("stats", {"matches": 0, "wins": 0, "losses": 0, "draws": 0, "leaves": 0})
        stats["matches"] = int(stats.get("matches", 0)) + 1
        outcome_stat = {
            "win": "wins",
            "loss": "losses",
            "draw": "draws",
            "incomplete_leave": "leaves",
        }.get(ai_outcome)
        if outcome_stat:
            stats[outcome_stat] = int(stats.get(outcome_stat, 0)) + 1

        bucket["unit_costs_hash"] = c_hash
        lessons = [
            item for item in bucket.get("lessons", [])
            if isinstance(item, dict) and (not item.get("unit_costs_hash") or item["unit_costs_hash"] == c_hash)
        ]

        drop_set = set(review.get("drop_ids") or [])
        dropped = [item["id"] for item in lessons if item.get("id") in drop_set]
        lessons = [item for item in lessons if item.get("id") not in drop_set]

        existing_norms = {_normalize_rule(str(item.get("rule", ""))) for item in lessons}
        next_id = int(bucket.get("next_id") or 1)
        for item in lessons:
            m = re.fullmatch(r"L(\d+)", str(item.get("id", "")))
            if m:
                next_id = max(next_id, int(m.group(1)) + 1)

        added = []
        for item in review.get("lessons") or []:
            norm = _normalize_rule(item["rule"])
            if not norm or norm in existing_norms:
                continue
            existing_norms.add(norm)
            entry = {
                "id": f"L{next_id}",
                "tag": item["tag"],
                "rule": item["rule"],
                "updated_at": now,
                "source_match": match_id,
                "rules_hash": r_hash,
                "unit_costs_hash": c_hash,
            }
            next_id += 1
            lessons.append(entry)
            added.append({"id": entry["id"], "tag": entry["tag"], "rule": entry["rule"]})

        if len(lessons) > MAX_LESSONS_PER_BUCKET:
            overflow = lessons[:-MAX_LESSONS_PER_BUCKET]
            dropped.extend(item.get("id") for item in overflow if item.get("id"))
            lessons = lessons[-MAX_LESSONS_PER_BUCKET:]

        bucket["next_id"] = next_id
        bucket["lessons"] = lessons

        recent = bucket.setdefault("recent_reviews", [])
        recent.append({
            "match_id": match_id,
            "time": now,
            "round": round_number,
            "ai_outcome": ai_outcome,
            "end_reason": end_reason,
            "match_summary": review.get("match_summary", ""),
            "mistakes": review.get("mistakes", []),
            "good_plays": review.get("good_plays", []),
        })
        if len(recent) > MAX_RECENT_REVIEWS:
            del recent[:-MAX_RECENT_REVIEWS]

        ip = _normalize_ip(client_ip)
        pname = _normalize_player_name(player_name)
        added_tendencies: list[dict] = []
        dropped_tendencies: list[str] = []
        player_profile_id = ""
        profile = _merge_or_create_player(store, ip, pname, now)
        if profile is not None:
            player_profile_id = str(profile.get("id", ""))
            pstats = profile.setdefault("stats_by_bucket", {}).setdefault(
                bkey, {"matches": 0, "wins": 0, "losses": 0, "draws": 0, "leaves": 0}
            )
            pstats["matches"] = int(pstats.get("matches", 0)) + 1
            if outcome_stat:
                pstats[outcome_stat] = int(pstats.get(outcome_stat, 0)) + 1

            tmap = profile.setdefault("tendencies", {})
            t_list = [
                item for item in tmap.get(bkey, [])
                if isinstance(item, dict) and (not item.get("unit_costs_hash") or item["unit_costs_hash"] == c_hash)
            ]
            drop_t_set = set(review.get("drop_tendency_ids") or [])
            dropped_tendencies = [
                item["id"] for item in t_list
                if item.get("id") in drop_t_set or item.get("_alias_id") in drop_t_set
            ]
            t_list = [
                {k: v for k, v in item.items() if k != "_alias_id"}
                for item in t_list
                if item.get("id") not in drop_t_set and item.get("_alias_id") not in drop_t_set
            ]
            for other_items in tmap.values():
                if isinstance(other_items, list):
                    for it in other_items:
                        if isinstance(it, dict):
                            it.pop("_alias_id", None)

            existing_t_norms = {_normalize_rule(str(item.get("rule", ""))) for item in t_list}
            next_tid = _next_tid_for_profile(profile)
            for rule_text in review.get("opponent_tendencies") or []:
                norm = _normalize_rule(rule_text)
                if not norm or norm in existing_t_norms:
                    continue
                existing_t_norms.add(norm)
                t_entry = {
                    "id": f"T{next_tid}",
                    "rule": rule_text,
                    "updated_at": now,
                    "source_match": match_id,
                    "rules_hash": r_hash,
                    "unit_costs_hash": c_hash,
                }
                next_tid += 1
                t_list.append(t_entry)
                added_tendencies.append({"id": t_entry["id"], "rule": t_entry["rule"]})

            if len(t_list) > MAX_TENDENCIES_PER_BUCKET:
                overflow_t = t_list[:-MAX_TENDENCIES_PER_BUCKET]
                dropped_tendencies.extend(item.get("id") for item in overflow_t if item.get("id"))
                t_list = t_list[-MAX_TENDENCIES_PER_BUCKET:]

            profile["next_tid"] = next_tid
            tmap[bkey] = t_list

        store["updated_at"] = now
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(store, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        _replace_text(path, text)
        _replace_text(path.with_suffix(".md"), render_experience_markdown(store))
        return {
            "added": added,
            "dropped": dropped,
            "added_tendencies": added_tendencies,
            "dropped_tendencies": dropped_tendencies,
            "player_profile_id": player_profile_id,
            "duplicate": False,
        }
