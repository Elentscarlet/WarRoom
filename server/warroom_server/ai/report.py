"""Human-readable companion to the local single-player decision log."""

from datetime import datetime
import json
import re


def _block(text, language="text"):
    # Treat model replies as literal data even if they contain Markdown or HTML.
    fence = "`" * max(3, 1 + max((len(s) for s in re.findall(r"`+", text)), default=0))
    return f"{fence}{language}\n{text}\n{fence}"


def _json(value):
    return _block(json.dumps(value, ensure_ascii=False, indent=2), "json")


def _details(label, block):
    return f"<details>\n<summary>{label}</summary>\n\n{block}\n\n</details>"


def _selection(selected):
    if not selected:
        return "本次尚无采纳记录。"
    if selected.get("surrender"):
        note = selected.get("plan_note")
        return f"**AI 主动投降**（{note}）" if note else "**AI 主动投降**"
    if "orders" in selected:
        orders = selected["orders"]
        reorg = selected.get("reorg") or []
        summary = f"石油出价 **{selected['oil_bid']}**，共 **{len(orders)}** 条指令。"
        parts = []
        if selected.get("plan_note"):
            parts.append(f"**战略备忘**：{selected['plan_note']}")
        if reorg:
            reorg_lines = ["**战前整编**", ""]
            for step in reorg:
                if step.get("op") == "merge":
                    reorg_lines.append(f"- 合并：`{step['from_unit_id']}` → `{step['to_unit_id']}`")
                elif step.get("op") == "split":
                    items = "、".join(f"{k} × {v}" for k, v in step.get("strength", {}).items())
                    reorg_lines.append(f"- 拆分：`{step['unit_id']}` 拆出 {items} → 新编号 `{step['new_unit_id']}`")
            parts.append("\n".join(reorg_lines))
        if not orders:
            parts.append(summary + "全军留守。")
            return "\n\n".join(parts)
        lines = [summary, "", "| 顺序 | 部队 | 起点 | 目标 |", "|---:|---|---|---|"]
        for index, order in enumerate(orders, 1):
            lines.append(f"| {index} | {order['unit_id']} | {order['from_tile_id']} | {order['to_tile_id']} |")
        parts.append("\n".join(lines))
        return "\n\n".join(parts)
    names = {"inf": "步兵", "art": "炮兵", "arm": "装甲", "ftr": "战斗机", "bmr": "轰炸机",
             "SS": "潜艇", "CR": "巡洋舰", "CV": "航母", "BB": "战列舰"}
    if "stances" in selected:
        lines = [f"战场 **{selected['tile_id']}**", "", "| 兵种 | 姿态 | 数量 |", "|---|---|---:|"]
        for troop, choices in selected["stances"].items():
            for stance, count in choices.items():
                if count:
                    lines.append(f"| {names.get(troop, troop)} | {stance} | {count} |")
        return "\n".join(lines)
    units = "、".join(f"{names.get(k, k)} × {v}" for k, v in selected.get("units", {}).items())
    relief = selected.get("relief_count", int(bool(selected.get("relief_payment"))))
    if relief:
        units = "、".join(filter(None, [units, f"减压物资 × {relief}"]))
    if not units:
        units = "保留资源"
    lines = [f"采购方案 **{units}**", "", "| 资源 | 消耗 | 剩余 |", "|---|---:|---:|"]
    for k, name in (("oil", "石油"), ("iron", "钢铁"), ("osr", "民用物资")):
        lines.append(f"| {name} | {selected['cost'][k]} | {selected['remaining'][k]} |")
    if selected.get("allocations"):
        lines += ["", "| 工厂 | 生产分配 |", "|---|---|"]
        for tid, troops in selected["allocations"].items():
            items = "、".join(f"{names.get(k, k)} × {n}" for k, n in troops.items())
            lines.append(f"| {tid} | {items} |")
    if selected.get("reserve_reason"):
        lines += ["", "**资源结余说明**", "", _block(selected["reserve_reason"])]
    return "\n".join(lines)


def _extract_static_map(system_text):
    marker = "## 静态地图 (map)\n"
    idx = system_text.find(marker)
    if idx < 0:
        return {}
    block = system_text[idx + len(marker):].split("\n\n## ", 1)[0].strip()
    if block.startswith("{"):
        try:
            data = json.loads(block)
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}
    result = {}
    for line in block.splitlines():
        parts = [p.strip() for p in line.split("|")]
        if not parts or not parts[0]:
            continue
        head = parts[0].split(" ", 1)
        tid = head[0]
        info = {"name": head[1] if len(head) > 1 else tid}
        for part in parts[1:]:
            if part == "海":
                info["sea"] = True
            elif part == "首都":
                info["capital"] = True
            elif part.startswith("vp") and part[2:].isdigit():
                info["vp"] = int(part[2:])
            elif part.startswith("邻:"):
                info["neighbors"] = [x for x in part[2:].split(",") if x]
            elif part.startswith("铁:"):
                info["rail"] = [x for x in part[2:].split(",") if x]
            elif part.startswith("港:"):
                info["ports"] = [x for x in part[2:].split(",") if x]
            elif part.startswith("产:"):
                inc = {}
                for item in part[2:].split(","):
                    m = re.match(r"([a-z]+)(\d+)$", item)
                    if m:
                        inc[m.group(1)] = int(m.group(2))
                if inc:
                    info["base_income"] = inc
        result[tid] = info
    return result


def _briefing(payload, static_map=None):
    totals = payload.get("on_map_totals")
    if not totals:
        return ""
    lines = ["### 决策前战况", "", "| 国家 | 陆军 | 空军 | 海军 | 油 / 铁 / 民用物资 | 压力 |",
             "|---|---:|---:|---:|---|---|"]
    for cid, types in totals.items():
        nation = payload["nations"][cid]
        counts = [sum(types.get(k, 0) for k in group)
                  for group in (("inf", "art", "arm"), ("ftr", "bmr"), ("SS", "CR", "CV", "BB"))]
        stock = " / ".join(str(nation["stockpile"][k]) for k in ("oil", "iron", "osr"))
        lines.append(f"| {cid} | {counts[0]} | {counts[1]} | {counts[2]} | {stock} | "
                     f"{nation['stress']}/{nation['pressure_limit']} |")
    lines += ["", "| 地块 | 控制国 | 战略价值 | 驻军（陆 / 空 / 海） | 工厂产能 |",
              "|---|---|---:|---|---:|"]
    for tid, tile in payload["board"].items():
        meta = (static_map or {}).get(tid, {})
        armies = []
        for cid, branches in tile.get("stationed", {}).items():
            count = " / ".join(str(branches.get(k, 0)) for k in ("army", "air_force", "navy"))
            armies.append(f"{cid} {count}")
        is_sea = tile.get("sea", meta.get("sea", False))
        name = tile.get("name", meta.get("name", ""))
        vp = tile.get("vp", meta.get("vp", 0))
        owner = tile["owner"] or ("海域" if is_sea else "中立")
        label = f"{tid} {name}".strip()
        lines.append(f"| {label} | {owner} | {vp} | "
                     f"{'、'.join(armies) or '—'} | {tile.get('factory_limit', '—')} |")
    return "\n".join(lines)


def _match_summary_md(record):
    outcome_zh = {
        "win": "AI 获胜",
        "loss": "玩家获胜",
        "draw": "平局",
        "incomplete_leave": "玩家离场结束（≥3 回合）",
    }.get(record.get("ai_outcome"), str(record.get("ai_outcome", "")))
    time = datetime.fromisoformat(record["time"]).astimezone().strftime("%Y-%m-%d %H:%M:%S %z")
    lines = [
        f"## 对局结算摘要 · 第 {record.get('round')} 轮 · {outcome_zh}",
        f"{time} · 结束原因 `{record.get('end_reason')}` · AI `{record.get('ai_country')}` ({record.get('ai_mode')}) · "
        f"版本 `{record.get('game_version') or '-'}` · rules `{record.get('rules_hash')}` · costs `{record.get('unit_costs_hash')}`",
    ]
    if record.get("estimated_leader"):
        lines.append(f"离场时局势评估领先方：`{record['estimated_leader']}`")
    nations = record.get("nations") or {}
    if nations:
        lines += [
            "",
            "| 国家 | 棋子数 | 地块 / VP / 首都 | 压力 / 状态 | 油 / 铁 / 民用物资 |",
            "|---|---:|---|---|---|",
        ]
        for cid, info in nations.items():
            sp = info.get("stockpile", {})
            stock = f"{sp.get('oil', 0)} / {sp.get('iron', 0)} / {sp.get('osr', 0)}"
            lines.append(
                f"| {cid} | {info.get('total_units', 0)} | "
                f"{info.get('tiles', 0)} / {info.get('vp', 0)} / {info.get('capitals', 0)} | "
                f"{info.get('stress', 0)}/{info.get('pressure_limit', 0)} ({info.get('status', '')}) | {stock} |"
            )
    usage = record.get("usage")
    if isinstance(usage, dict) and usage.get("requests"):
        lines += [
            "",
            (
                f"累计 Gemini CLI 请求 {usage['requests']} 次 · 命中 {usage.get('hit', 0)} / 未命中 {usage.get('miss', 0)} Token · "
                f"输出 {usage.get('output', 0)} Token"
                if record.get("ai_mode") == "gemini_cli"
                else (
                    f"累计 DeepSeek 请求 {usage['requests']} 次 · 命中 {usage.get('hit', 0)} / 未命中 {usage.get('miss', 0)} Token · "
                    f"输出 {usage.get('output', 0)} Token · 估算花费 ¥{float(usage.get('cost_yuan', 0)):.5f}"
                )
            ),
        ]
    return "\n".join(lines)


def _match_review_md(record):
    time = datetime.fromisoformat(record["time"]).astimezone().strftime("%Y-%m-%d %H:%M:%S %z")
    status = record.get("status", "unknown")
    meta = [f"{time}", f"状态 `{status}`"]
    if record.get("model"):
        meta.append(f"模型 `{record['model']}`")
    if record.get("ms"):
        meta.append(f"耗时 {record['ms']} ms")
    counts = record.get("tokens")
    if counts:
        meta.append(
            f"输入 {counts['hit'] + counts['miss']} Token（缓存命中 {counts['hit']}）"
            f" · 输出 {counts['output']} Token"
        )
    lines = [
        f"## 赛后 AI 自动复盘 · {record.get('country', '')}",
        " · ".join(meta),
    ]
    review = record.get("review")
    if isinstance(review, dict):
        if review.get("match_summary"):
            lines += ["", f"**本局总结**：{review['match_summary']}"]
        if review.get("mistakes"):
            lines += ["", "**主要失误**"] + [f"- {m}" for m in review["mistakes"]]
        if review.get("good_plays"):
            lines += ["", "**有效打法**"] + [f"- {g}" for g in review["good_plays"]]
    added = record.get("added_lessons") or []
    if added:
        lines += ["", "**新增跨局经验**"]
        for item in added:
            lines.append(f"- `{item.get('id', '')}` [{item.get('tag', '')}] {item.get('rule', '')}")
    dropped = record.get("dropped_lesson_ids") or []
    if dropped:
        lines += ["", f"**已替换/清理旧经验**：{', '.join(f'`{i}`' for i in dropped)}"]
    added_t = record.get("added_tendencies") or []
    if added_t:
        pid = record.get("player_profile_id") or ""
        header = f"**新增对手倾向** (`{pid}`)" if pid else "**新增对手倾向**"
        lines += ["", header]
        for item in added_t:
            lines.append(f"- `{item.get('id', '')}` {item.get('rule', '')}")
    dropped_t = record.get("dropped_tendency_ids") or []
    if dropped_t:
        lines += ["", f"**已替换/清理旧对手倾向**：{', '.join(f'`{i}`' for i in dropped_t)}"]
    return "\n".join(lines)


def markdown_report(records):
    if not records:
        return "# 单人 AI 决策日志\n"
    outputs = {r["decision_id"]: r for r in records if r["event"] == "output"}
    # Older logs have no explicit link from an offline decision to its failed request.
    fallbacks = {}
    for previous, following in zip(records, records[1:]):
        if (previous["event"] == "output" and following["event"] == "decision"
                and following.get("fallback_reason") == previous.get("status")
                and following.get("status") == "applied"
                and all(previous[k] == following[k] for k in ("round", "phase", "country"))):
            fallbacks[previous["decision_id"]] = following
    parts = ["# 单人 AI 决策日志", f"对局 `{records[0]['match_id']}`",
             "采纳表示计划已提交。实际移动和战果取决于随后结算。"]
    for request in records:
        if request["event"] == "output":
            continue
        if request["event"] == "match_summary":
            parts.append(_match_summary_md(request))
            continue
        if request["event"] == "match_review":
            parts.append(_match_review_md(request))
            continue
        offline = request["event"] == "decision"
        result = request if offline else outputs.get(request["decision_id"], {})
        phase = {"PLANNING": "战略规划", "PRODUCTION": "生产", "COMBAT": "战斗姿态"}[request["phase"]]
        source = "离线策略" if offline else ("Gemini CLI" if request.get("source") == "gemini_cli" else "DeepSeek")
        time = datetime.fromisoformat(request["time"]).astimezone().strftime("%Y-%m-%d %H:%M:%S %z")
        status = result.get("status", "等待回复")
        parts += [f"## 第 {request['round']} 轮 · {phase} · {request['country']} · {source}",
                  f"{time} · {status} · 决策编号 `{request['decision_id']}`"]
        static_map = None
        if offline:
            if request.get("fallback_reason"):
                parts.append(f"切换原因 `{request['fallback_reason']}`")
            payload = request["input"]
        else:
            enabled = request["thinking"] == "enabled"
            limit = request.get("max_tokens")
            cap = f"{limit} Token" if limit else "由 API 决定"
            parts.append(f"模型 `{request['model']}` · 思考{'开启' if enabled else '关闭'} · 输出上限{cap}")
            if enabled and request.get("reasoning_effort"):
                parts.append(f"思考强度 `{request['reasoning_effort']}`")
            if result:
                parts.append(f"耗时 {result['ms']} ms · 结束原因 `{result.get('finish_reason') or '未知'}`")
            counts = result.get("tokens")
            if counts:
                parts.append(f"输入 {counts['hit'] + counts['miss']} Token（缓存命中 {counts['hit']}）"
                             f" · 输出 {counts['output']} Token（含思考 {counts['reasoning']}）")
            system, user = request["messages"][0], request["messages"][1]
            static_map = _extract_static_map(system["content"])
            payload = json.loads(user["content"])
            parts.append(_details("系统提示词", _block(system["content"])))
            if len(request["messages"]) > 2:
                parts.append(f"**校验失败重试**：{request['messages'][-1]['content']}")
        if payload.get("on_map_totals"):
            parts.append(_briefing(payload, static_map))
        parts.append(_details("输入战况与可用行动", _json(payload)))
        if not result:
            continue
        if not offline:
            reasoning = result.get("reasoning_content")
            missing = "接口未返回思考内容。" if enabled else "本次请求未开启思考模式。"
            parts.append(_details(f"{source} 思考内容", _block(reasoning) if reasoning else missing))
            content = result.get("content")
            if result.get("finish_reason") == "length":
                if counts and counts["reasoning"] == counts["output"] > 0 and not (content or "").strip():
                    reply = f"**输出已截断。** 全部 {counts['output']} 个输出 Token 都用于思考，未生成决策正文。"
                elif (content or "").strip():
                    reply = "**输出已截断，以下内容没有提交。**\n\n" + _block(content)
                else:
                    reply = "**输出已截断，未返回可提交的决策正文。**"
            elif content and result.get("status") == "applied":
                try:
                    reply = _json(json.loads(content))
                except ValueError:
                    reply = _block(content)
            else:
                reply = _block(content) if content else "未收到回复正文。"
            parts += ["### 模型回复", reply]
        else:
            parts.append(_details("离线策略输出", _json(result["answer"])))
        fallback = fallbacks.get(request["decision_id"])
        if fallback:
            parts += ["### 采纳结果 · 离线策略已接管", _selection(fallback["selected"])]
        elif not result.get("selected"):
            parts += ["### 采纳结果", "模型回复未采纳，日志中尚未找到对应的接管记录。"]
        else:
            parts += ["### 采纳结果", _selection(result["selected"])]
    return "\n\n".join(parts) + "\n"
