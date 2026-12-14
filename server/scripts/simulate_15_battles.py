"""Reproducible 15-battle combat simulation using actual GameEngine & combat_session."""

from __future__ import annotations

import json
import random
import sys
from dataclasses import replace
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "server"))

from warroom_server.game import combat_session as cs
from warroom_server.game.engine import GameEngine
from warroom_server.game.models import CountryStatus, Resources, Unit, UnitType
from warroom_server.game.phases import Phase
from warroom_server.scenarios import load_setup

SCENARIO_PATH = PROJECT_ROOT / "warroom" / "data" / "global_war.json"


def _make_engine(setup, rng_seed: int, tile_id: str, units_spec: list[tuple[str, str, UnitType, dict[str, int]]], *, extra_tiles: dict | None = None, extra_countries: dict | None = None, turn_order: tuple[str, ...] = ("GER", "ITA", "JPN", "UK", "USA", "SOV", "CHN")) -> GameEngine:
    countries = {cid: c for cid, c in setup.countries.items()}
    if extra_countries:
        for cid, patches in extra_countries.items():
            countries[cid] = replace(countries[cid], **patches)
    tiles = dict(setup.tiles)
    tiles[tile_id] = replace(tiles[tile_id], in_conflict=True)
    if extra_tiles:
        for tid, patches in extra_tiles.items():
            tiles[tid] = replace(tiles[tid], **patches)
    units = {}
    for cid, uid, utype, strength in units_spec:
        units[(cid, uid)] = Unit(
            id=uid,
            tile_id=tile_id,
            unit_type=utype,
            strength=dict(strength),
            used=False,
        )
    eng = GameEngine.from_scenario(
        {cid: "p1" for cid in countries},
        setup.round_state.officers,
        scenario_path=SCENARIO_PATH,
    )
    eng._state = replace(
        eng._state,
        round_state=replace(eng._state.round_state, phase=Phase.COMBAT),
        countries=countries,
        tiles=tiles,
        units=units,
        turn_order=turn_order,
    )
    return eng


def _auto_resolve_battle(
    eng: GameEngine, tile_id: str, seed: int, title: str, stances: list[tuple[str, list[dict]]] | None = None
) -> list[str]:
    rng = random.Random(seed)
    lines: list[str] = [f"## {title} (`{tile_id}`)"]

    def _roll_d12(n: int) -> dict[str, int]:
        counts = {c: 0 for c in cs.COLORS}
        for _ in range(max(0, n)):
            counts[rng.choice(cs.DICE_FACES)] += 1
        return counts

    orig_roll = cs.roll_d12_batch
    cs.roll_d12_batch = _roll_d12
    try:
        eng.combat_open_session(tile_id)
        sess = eng.state.combat_sessions[tile_id]
        lines.append(
            f"- **参战方**: `{', '.join(sess['participants'])}` | **先手阵营**: `{sess['first_side']}`"
        )
        init_counts: dict[str, dict[str, int]] = {}
        for t in sess["tokens"]:
            init_counts.setdefault(t["country_id"], {})[t["troop"]] = (
                init_counts.get(t["country_id"], {}).get(t["troop"], 0) + 1
            )
        lines.append(f"- **初始兵力**: `{json.dumps(init_counts, ensure_ascii=False)}`")

        if stances:
            for cid, upd in stances:
                eng.combat_set_stance(cid, tile_id, upd)

        for p in list(eng.state.combat_sessions[tile_id]["participants"]):
            eng.combat_confirm(p, tile_id, True)

        step = 0
        while tile_id in eng.state.combat_sessions and step < 120:
            step += 1
            sess = eng.state.combat_sessions[tile_id]
            stage = sess["stage"]
            if stage == "done":
                needed = cs.countries_needing_repair_decision(sess, eng.state.countries)
                for cid in needed:
                    # Repair up to 1 damaged unit if stockpile >= 2, else skip
                    c_obj = eng.state.countries[cid]
                    tok_1hp = next(
                        (
                            t for t in sess["tokens"]
                            if t["country_id"] == cid and t["troop"] != "SS"
                            and int(t["hp"]) == 1 and int(t["hp"]) < int(t["max_hp"])
                            and not t.get("escaped", False)
                        ),
                        None,
                    )
                    if tok_1hp and c_obj.stockpile.osr > 0:
                        eng.combat_repair_unit(cid, tile_id, tok_1hp["troop"], tok_1hp["stance"], "osr")
                        lines.append(f"  - [战后修理] `{cid}` 消耗 1 物资修复 `{tok_1hp['troop']}({tok_1hp['stance']})` -> 满血")
                for p in list(sess["participants"]):
                    if tile_id in eng.state.combat_sessions:
                        eng.combat_finalize(tile_id, country_id=p)
                break

            if not sess["rolled"]:
                for p in list(sess["participants"]):
                    eng.combat_roll_or_advance(tile_id, country_id=p)
                sess_after = eng.state.combat_sessions[tile_id]
                b_idx = sess_after.get("batch_index", 0)
                side_b = sess_after.get("active_batch_side", "")
                raw = sess_after.get("raw_rolls", {})
                lines.append(
                    f"  - [第{b_idx}批/{sess_after['stage']}] 投骰方=`{side_b or 'both'}` | 原始骰面=`{json.dumps(raw, ensure_ascii=False)}` | 锁定优势=`{sess_after.get('surface_advantage')}` | 剩余待投=`{sess_after.get('remaining_dice')}`"
                )
                continue

            # Resolve bombing black dice if any
            bmb_black = sess.get("pending_bombing_black", {})
            if stage == "bombing" and any(int(v) > 0 for v in bmb_black.values()):
                for bside, cnt in bmb_black.items():
                    if int(cnt) > 0:
                        actor = next(p for p in sess["participants"] if cs._side_of(p) == bside)
                        t_obj = eng.state.tiles[tile_id]
                        if not sess["is_sea"] and (t_obj.railway_usable or t_obj.port_usable):
                            eng.combat_assign_bombing_black(actor, tile_id, "infrastructure", "")
                            lines.append(f"  - [轰炸黑骰] `{actor}` 破坏 `{tile_id}` 设施")
                        else:
                            for rkey in ("oil", "iron", "osr"):
                                try:
                                    eng.combat_assign_bombing_black(actor, tile_id, "resource", rkey)
                                    lines.append(f"  - [轰炸黑骰] `{actor}` 扣减敌方 `{rkey}` 1点")
                                    break
                                except ValueError:
                                    continue
                continue

            # Resolve escort decision if pending
            esc = sess.get("pending_escort_target")
            if isinstance(esc, dict):
                eside = esc["side"]
                cr_tok = next(
                    (
                        t for t in sess["tokens"]
                        if cs._side_of(t["country_id"]) == eside
                        and t["troop"] == "CR" and t["stance"] == "护航"
                        and int(t["hp"]) > 0 and not t.get("escaped", False)
                    ),
                    None,
                )
                if cr_tok and rng.random() < 0.5:
                    hp_before = cr_tok["hp"]
                    eng.combat_assign_hit(cr_tok["country_id"], tile_id, esc["color"], "CR", "护航", actor_country_id=cr_tok["country_id"])
                    hp_after = next(t["hp"] for t in eng.state.combat_sessions[tile_id]["tokens"] if t["token_id"] == cr_tok["token_id"])
                    lines.append(f"  - [护航拦截] `{cr_tok['country_id']}` CR(护航) 拦截 `{esc['color']}` (原目标 `{esc['country_id']} {esc['troop']}`): HP {hp_before}->{hp_after}")
                else:
                    def_cid = next(p for p in sess["participants"] if cs._side_of(p) == eside)
                    eng.combat_decline_escort(def_cid, tile_id)
                    hp_after = next(t["hp"] for t in eng.state.combat_sessions[tile_id]["tokens"] if t["token_id"] == esc["token_id"])
                    lines.append(f"  - [拒绝护航] `{def_cid}` 拒绝拦截 `{esc['color']}` -> 命中 `{esc['country_id']} #{esc['unit_id']} {esc['troop']}` (HP->{hp_after})")
                continue

            # Resolve pending hits manually (attacker chooses!)
            pend = sess.get("pending_hits", {})
            assigned_any = False
            for tside in ("axis", "allies"):
                hits_map = pend.get(tside, {})
                if not any(int(v) > 0 for v in hits_map.values()):
                    continue
                color = next(c for c in cs.COLORS if int(hits_map.get(c, 0)) > 0)
                actor_side = "allies" if tside == "axis" else "axis"
                actor_cid = next(p for p in sess["participants"] if cs._side_of(p) == actor_side)
                cands = [
                    t for t in sess["tokens"]
                    if cs._side_of(t["country_id"]) == tside
                    and int(t["hp"]) > 0 and not t.get("escaped", False)
                    and cs._can_hit_token(color, t, stage, False)
                ]
                # Damaged-first within same (troop, stance)
                if cands:
                    chosen_slot = (cands[0]["troop"], cands[0]["stance"])
                    slot_cands = [t for t in cands if (t["troop"], t["stance"]) == chosen_slot]
                    min_hp = min(int(t["hp"]) for t in slot_cands)
                    target = next(t for t in slot_cands if int(t["hp"]) == min_hp)
                    hp_before = target["hp"]
                    eng.combat_assign_hit(
                        target["country_id"], tile_id, color, target["troop"], target["stance"],
                        actor_country_id=actor_cid, unit_id=target["unit_id"],
                    )
                    hp_after = next(t["hp"] for t in eng.state.combat_sessions[tile_id]["tokens"] if t["token_id"] == target["token_id"])
                    lines.append(
                        f"  - [手动分伤] `{actor_cid}` 分配 `{color}` -> `{target['country_id']} #{target['unit_id']} {target['troop']}({target['stance']})`: HP {hp_before}->{hp_after}"
                    )
                    assigned_any = True
                    break
            if assigned_any:
                continue

            # Otherwise advance batch/stage
            any_p = sess["participants"][0]
            eng.combat_roll_or_advance(tile_id, country_id=any_p)
    finally:
        cs.roll_d12_batch = orig_roll

    # Final post-battle summary
    t_final = eng.state.tiles[tile_id]
    surv = {
        f"{cid}:{uid}": dict(u.strength)
        for (cid, uid), u in eng.state.units.items()
        if u.tile_id == tile_id
    }
    stocks = {
        cid: {"oil": c.stockpile.oil, "iron": c.stockpile.iron, "osr": c.stockpile.osr, "medals": c.medals, "stress": c.stress}
        for cid, c in eng.state.countries.items()
        if cid in init_counts or (c.tile_ids and tile_id in c.tile_ids)
    }
    owner = next((cid for cid, c in eng.state.countries.items() if tile_id in c.tile_ids), None)
    lines.append(
        f"- **战后结果**: 归属=`{owner}` | 冲突=`{t_final.in_conflict}` | 铁路可用=`{t_final.railway_usable}` | 港口可用=`{t_final.port_usable}`"
    )
    lines.append(f"- **战后幸存**: `{json.dumps(surv, ensure_ascii=False)}`")
    lines.append(f"- **阵亡统计**: `{json.dumps(eng.state.round_casualties, ensure_ascii=False)}`")
    lines.append(f"- **库存/勋章/压力**: `{json.dumps(stocks, ensure_ascii=False)}`\n")
    return lines


def main() -> None:
    setup = load_setup({cid: "p1" for cid in json.loads(SCENARIO_PATH.read_text(encoding="utf-8"))["countries"]},
                       GameEngine.from_scenario({cid: "p1" for cid in json.loads(SCENARIO_PATH.read_text(encoding="utf-8"))["countries"]},
                                                setup_officers := load_setup({cid: "p1" for cid in json.loads(SCENARIO_PATH.read_text(encoding="utf-8"))["countries"]},
                                                                             type("O", (), {"scheduler": "p1", "planning": None, "combat": None, "economy_morale_production": None, "lead_for": lambda s, p: "p1"})(),
                                                                             scenario_path=SCENARIO_PATH).round_state.officers,
                                                scenario_path=SCENARIO_PATH).state.round_state.officers,
                       scenario_path=SCENARIO_PATH)

    scenarios = [
        ("第1场 东线陆战交替投骰 (R1)", "R1", 101, [("GER", "11", UnitType.ARMY, {"inf": 3, "art": 1}), ("SOV", "12", UnitType.ARMY, {"inf": 3, "arm": 1})], None, None, None),
        ("第2场 大批次 12v21 陆战 (R2)", "R2", 102, [("GER", "11", UnitType.ARMY, {"arm": 3}), ("SOV", "12", UnitType.ARMY, {"arm": 5, "inf": 1})], None, None, [("GER", [{"troop": "arm", "to_stance": "进攻", "count": 3}]), ("SOV", [{"troop": "arm", "to_stance": "进攻", "count": 5}])]),
        ("第3场 联军同姿态区分与显式修理 (G1)", "G1", 103, [("GER", "11", UnitType.ARMY, {"inf": 2}), ("UK", "12", UnitType.ARMY, {"inf": 1}), ("USA", "13", UnitType.ARMY, {"inf": 1})], None, None, None),
        ("第4场 战略轰炸翻面产能与黑骰 (G7)", "G7", 104, [("SOV", "21", UnitType.AIR_FORCE, {"bmr": 2}), ("SOV", "22", UnitType.ARMY, {"inf": 1}), ("GER", "23", UnitType.ARMY, {"inf": 1})], {"G7": {"conflict_production": Resources(0, 1, 0)}}, None, None),
        ("第5场 纯空战跳过陆战 (R3)", "R3", 105, [("GER", "31", UnitType.AIR_FORCE, {"ftr": 2}), ("SOV", "32", UnitType.AIR_FORCE, {"ftr": 2})], None, None, None),
        ("第6场 海战巡洋舰跨国护航 (A-1)", "A-1", 106, [("UK", "41", UnitType.NAVY, {"CR": 1}), ("USA", "42", UnitType.NAVY, {"BB": 1, "CV": 1}), ("GER", "43", UnitType.NAVY, {"BB": 1, "CR": 1, "SS": 1})], None, None, None),
        ("第7场 潜艇潜航与白骰免疫 (A-8)", "A-8", 107, [("GER", "51", UnitType.NAVY, {"SS": 2}), ("UK", "52", UnitType.NAVY, {"BB": 1, "CR": 1})], None, None, None),
        ("第8场 蓝区港口加成与免费修船 (P-1)", "P-1", 108, [("JPN", "61", UnitType.NAVY, {"BB": 1, "CR": 1}), ("USA", "62", UnitType.NAVY, {"BB": 1, "CR": 1})], None, {"JPN": {"status": CountryStatus.LABOR_AND_CIVIL_UNREST}}, None),
        ("第9场 黄区港口失效对照 (P-1)", "P-1", 109, [("JPN", "61", UnitType.NAVY, {"BB": 1, "CR": 1}), ("USA", "62", UnitType.NAVY, {"BB": 1, "CR": 1})], None, {"JPN": {"status": CountryStatus.DYSFUNCTIONAL_INFRASTRUCTURE}}, None),
        ("第10场 单方无反击占领 (G8)", "G8", 110, [("SOV", "71", UnitType.ARMY, {"inf": 2, "arm": 1})], None, None, None),
        ("第11场 太平洋海空联合战 (P-12)", "P-12", 111, [("JPN", "81", UnitType.NAVY, {"CV": 1, "CR": 1}), ("JPN", "82", UnitType.AIR_FORCE, {"ftr": 1}), ("USA", "83", UnitType.NAVY, {"CV": 1, "BB": 1}), ("USA", "84", UnitType.AIR_FORCE, {"ftr": 1, "bmr": 1})], None, None, None),
        ("第12场 意大利地中海海战 (M-2)", "M-2", 112, [("ITA", "91", UnitType.NAVY, {"BB": 1, "CR": 2}), ("UK", "92", UnitType.NAVY, {"BB": 1, "CR": 1})], None, None, None),
        ("第13场 中日陆战 (C1)", "C1", 113, [("CHN", "101", UnitType.ARMY, {"inf": 4, "art": 1}), ("JPN", "102", UnitType.ARMY, {"inf": 2, "arm": 1})], None, None, None),
        ("第14场 轰炸+陆战三阶段完整流程 (G2)", "G2", 114, [("UK", "111", UnitType.AIR_FORCE, {"bmr": 1, "ftr": 1}), ("UK", "112", UnitType.ARMY, {"inf": 2, "arm": 1}), ("GER", "113", UnitType.ARMY, {"inf": 2, "art": 1}), ("GER", "114", UnitType.AIR_FORCE, {"ftr": 1})], None, None, None),
        ("第15场 进攻步兵免疫白骰对照 (R4)", "R4", 115, [("GER", "121", UnitType.ARMY, {"inf": 2}), ("SOV", "122", UnitType.ARMY, {"inf": 2})], None, None, [("GER", [{"troop": "inf", "to_stance": "进攻", "count": 2}])]),
    ]

    all_lines = ["# 15 场战斗结算自动模拟日志（基于当前 GameEngine + combat_session 实跑）\n"]
    for title, tid, seed, uspec, ex_tiles, ex_c, stances in scenarios:
        eng = _make_engine(setup, seed, tid, uspec, extra_tiles=ex_tiles, extra_countries=ex_c)
        all_lines.extend(_auto_resolve_battle(eng, tid, seed, title, stances=stances))

    out_path = Path(r"C:\Users\yeyiming\.gemini\antigravity\brain\adddf74e-e27f-465d-a932-71b7da3c40ba\battle_simulation_logs_fixed.md")
    out_path.write_text("\n".join(all_lines), encoding="utf-8")
    print(f"Generated 15 battle logs -> {out_path} ({len(all_lines)} lines)")


if __name__ == "__main__":
    main()
