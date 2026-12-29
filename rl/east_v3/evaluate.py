"""Paired Eastern Front evaluation using the same deterministic NumPy policy as live games."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import random
import time

from server.warroom_server.ai.decision import Decision
from server.warroom_server.game.phases import Phase
from server.warroom_server.game.replay import build_replay
from .env import (CAP, OIL_PROFILES, OTHER, SIDE, DecisionTreeOpponent, UnitType,
                  capital_pressure, episode_v3, opening_oil)
from .inference import _team, load_team, numpy_predict


def _write_summary(output, run):
    profile = run["opponent_oil"]
    bidding = {"high_oil": "高油（3 或 4 油）", "low_oil": "低油（0 或 1 油）"}.get(profile, "自主竞价")
    schedule = f"共 {run['pairs']} 对，每个种子交换阵营。对手首轮采用{bidding}。"
    if run["soviet_opening"]:
        schedule = f"共 {run['pairs']} 局，候选执德国，苏联采用 3 油开局 {run['soviet_opening']}。"
    lines = [f"# 东线评估 · {run['weights']} 对 {run['baseline']}", "",
             f"苏联策略 · {run['soviet_policy']}", "",
             f"起始种子 {run['seed']}，{schedule}", "",
             "| 候选方 | 胜 | 负 | 平 | 超时 | 前 5 回合内落败 | 败局中累计损失最高的地块（单位数） |",
             "| --- | ---: | ---: | ---: | ---: | ---: | --- |"]
    for cid, row in run["totals"]["candidate"].items():
        if run["soviet_opening"] and cid != "GER":
            continue
        top = run["losses_by_tile"][cid].most_common(5)
        tiles = "、".join(f"{tile}（{count}）" for tile, count in top) or "—"
        lines.append(f"| {cid} | {row['win']} | {row['loss']} | {row['draw']} | {row['timeout']} | "
                     f"{row['early_loss']} | {tiles} |")
    if run["losses"]:
        lines.extend(["", "## 败局复盘", "",
                      "伤亡含轰炸摧毁的在建单位。失地按首都、胜利点、生产能力和伤亡依次排序。"
                      "这些事件用于定位复盘位置，无法单独证明败因。", "",
                      "| 种子 | 候选方 | 结束回合 | 单场最大伤亡 | 关键失地 |",
                      "| --- | --- | ---: | --- | --- |"])
        for loss in run["losses"]:
            points = {}
            for item in loss["key_events"]:
                label = f"第 {item['round']} 回合 {item['tile']}"
                if item["reason"] == "loss":
                    label += f"（{item['count']}）"
                points[item["reason"]] = label
            lines.append(f"| [{loss['seed']}]({loss['file']}) | {loss['country']} | {loss['round']} | "
                         f"{points.get('loss', '—')} | {points.get('territory', '—')} |")
    (output / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (output / "summary.json").write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")


def _play_chunk(args):
    """Keep both sides of each seed together. Workers write only their unique loss files."""
    (weights, baseline, seeds, output, patch1_policy, use_search, use_micro_solver,
     use_movement_search, soviet_opening, opponent_oil) = args
    candidate_loader = load_team
    if use_search:
        from .search import load_team_full
        candidate_loader = load_team_full
    models = {
        "candidate": {c: candidate_loader(Path(weights), c) for c in SIDE},
        baseline: {} if baseline == "tree" else {
            c: load_team(Path(__file__).with_name("v32_pilot.npz"), c) if baseline == "pilot"
            else load_team(Path(__file__).with_name("v32_best.npz"), c) if baseline == "v32"
            else _team(c)
            for c in SIDE
        },
    }
    totals = {name: {c: Counter() for c in SIDE} for name in models}
    losses = []
    losses_by_tile = {c: Counter() for c in SIDE}
    search_elapsed = 0.0
    search_calls = 0
    solver_elapsed = 0.0
    solver_calls = 0

    def save_loss(state):
        if state.game_winner != SIDE[OTHER[side]]:
            return
        replay = build_replay(state)
        for event in replay["events"]:
            count = sum(event.get("casualties", {}).get(side, {}).values())
            if count and event.get("tile_id"):
                losses_by_tile[side][event["tile_id"]] += count
        points = []
        for item in replay["focus"]:
            if item["country"] == side:
                event = replay["events"][item["index"]]
                points.append({**item, "round": event["round"], "tile": event.get("tile_id", "")})
        record = {"seed": i, "country": side, "winner": state.game_winner,
                  "reason": state.game_over_reason, "round": state.round_state.round_number,
                  "file": f"{i}-{side}.json", "key_events": points}
        losses.append(record)
        (output / record["file"]).write_text(json.dumps({**record, "replay": replay},
                                                       ensure_ascii=False, indent=2), encoding="utf-8")

    def measure(decision, answer, result):
        state, cid = decision._state, decision._cid
        row = totals[players[cid]][cid]
        if decision._planning:
            if state.round_state.round_number == 1:
                row[f"opening_bid_{answer['oil_bid']}"] += 1
            cap = CAP[cid]
            if cap not in state.countries[cid].tile_ids or not capital_pressure(state, cid):
                return
            guards = {uid for (owner, uid), u in state.units.items()
                      if owner == cid and u.tile_id == cap and u.unit_type == UnitType.ARMY}
            if guards:
                row["threatened"] += 1
                row["vacated"] += int(guards <= {o["unit_id"] for o in answer["orders"]})
        else:
            iron = result["remaining"]["iron"]
            row["production"] += 1
            row["iron"] += iron
            row["iron_ge_20"] += int(iron >= 20)

    def _run_search_game(seed_val, cand_side):
        nonlocal search_elapsed, search_calls, solver_elapsed, solver_calls
        from server.warroom_server.ai.manager import advance
        from server.warroom_server.game.engine import GameEngine
        from server.warroom_server.game.phases import OfficerAssignments
        from server.warroom_server.scenarios import get_data_dir
        from .combat_solver import solve_battle_stances
        from .search import equilibrium_plan
        from .env import planning_steps, encode_production, encode_battle, _soviet_opening

        players_local = {cand_side: "candidate", OTHER[cand_side]: baseline}
        trees = {OTHER[cand_side]: DecisionTreeOpponent(seed=seed_val)} if baseline == "tree" else {}
        dice = random.Random(seed_val).getstate()
        engine = GameEngine.from_scenario(
            {"GER": "p1", "SOV": "p2"},
            OfficerAssignments("p1"),
            scenario_path=get_data_dir() / "eastern_front.json",
        )
        random.setstate(dice)
        last_bids = {"GER": -1, "SOV": -1}
        legacy = {OTHER[cand_side]} if baseline == "v31" else set()

        for _ in range(5000):
            s = engine.state
            if s.game_winner or s.round_state.round_number > 40:
                if output is not None:
                    save_loss(s)
                return s.game_winner or "timeout", s.round_state.round_number
            phase = s.round_state.phase
            if phase == Phase.ECONOMY:
                engine.settle_economy("p1", expected_round=s.round_state.round_number)
                continue
            if phase == Phase.PLANNING and s.turn_order_picker_queue and len(s.planning_bids) == 2:
                for c, b in s.planning_bids.items():
                    last_bids[c] = int(b)
            if phase == Phase.PLANNING and not s.turn_order_picker_queue:
                cid = next((c for c in ("GER", "SOV") if c not in trees and c not in s.planning_bids), None)
                if cid:
                    d = Decision(s, cid)
                    if soviet_opening and cid == "SOV" and s.round_state.round_number == 1:
                        plan = _soviet_opening(soviet_opening)
                    elif players_local[cid] == "candidate" and use_search:
                        t0 = time.perf_counter()
                        plan = equilibrium_plan(s, cid, last_bids[OTHER[cid]], team_own=models["candidate"][cid])
                        search_elapsed += time.perf_counter() - t0
                        search_calls += 1
                    else:
                        forced = opening_oil(opponent_oil, seed_val) if opponent_oil and cid != cand_side else None
                        steps = planning_steps(d, last_bids[OTHER[cid]], v32=cid not in legacy,
                                               patch1_policy=patch1_policy, opening_bid=forced)
                        act = None
                        while True:
                            try:
                                _, feat = steps.send(act)
                            except StopIteration as done:
                                plan = done.value
                                break
                            act = numpy_predict(models[players_local[cid]][cid][feat[0]], feat)
                    res = d.submit(engine, plan)
                    measure(d, plan, res)
                    continue
            if phase == Phase.PRODUCTION and not s.production_assigning:
                cid = next((c for c in ("GER", "SOV") if c not in trees and c not in s.phase_confirmations), None)
                if cid:
                    d = Decision(s, cid)
                    feat, plans = encode_production(s, cid, d, v32=cid not in legacy)
                    idx = numpy_predict(models[players_local[cid]][cid]["production"], feat)
                    res = d.submit(engine, plans[idx])
                    measure(d, plans[idx], res)
                    continue
            if phase == Phase.COMBAT:
                pair = next(
                    (
                        (c, tid)
                        for tid, sess in sorted(s.combat_sessions.items())
                        if sess["stage"] == "setup" and len(sess["participants"]) > 1
                        for c in ("GER", "SOV")
                        if c not in trees and c in sess["participants"] and c not in sess["confirmed_countries"]
                    ),
                    None,
                )
                if pair:
                    cid, tid = pair
                    d = Decision(s, cid, tid)
                    if players_local[cid] == "candidate" and use_micro_solver:
                        t0 = time.perf_counter()
                        sol = solve_battle_stances(s, cid, tid)
                        solver_elapsed += time.perf_counter() - t0
                        solver_calls += 1
                        d.submit(engine, {"stances": sol["stances"]})
                    else:
                        feat, plans = encode_battle(s, cid, d, v32=cid not in legacy)
                        idx = numpy_predict(models[players_local[cid]][cid]["battle"], feat)
                        d.submit(engine, plans[idx])
                    continue
            before = engine.state
            for country in ("GER", "SOV"):
                if engine.state.game_winner:
                    break
                if country in trees:
                    trees[country].act(engine, country)
                else:
                    is_cand = players_local[country] == "candidate"
                    advance(
                        engine, country,
                        defer=lambda e, c, t=None: (
                            (t is not None)
                            or (e.state.round_state.phase == Phase.PRODUCTION)
                            or (e.state.round_state.phase == Phase.PLANNING)
                        ),
                        adaptive=country not in legacy,
                        micro_solver=bool(is_cand and use_micro_solver),
                        movement_search=bool(is_cand and use_movement_search),
                    )
            if engine.state is not before:
                continue
            if engine.state.round_state.phase == Phase.COMBAT:
                if not engine.state.combat_sessions:
                    open_c = sorted(k for k, t in engine.state.tiles.items() if t.in_conflict and not t.conflict_flipped)
                    if open_c:
                        engine.combat_open_session(open_c[0])
                        continue
                else:
                    tid, sess = next(iter(engine.state.combat_sessions.items()))
                    if sess["stage"] == "done":
                        if sess.get("controller_candidates"):
                            engine.combat_select_controller(tid, sess["controller_candidates"][0])
                        else:
                            engine.combat_finalize(tid)
                    else:
                        engine.combat_roll_or_advance(tid)
                        engine.combat_auto_roll(tid)
                    continue
            raise RuntimeError(f"Eval game stalled: seed={seed_val} round={engine.state.round_state}")
        return "timeout", engine.state.round_state.round_number

    saved_rng = random.getstate()
    try:
        sides_to_play = ("GER",) if soviet_opening else SIDE
        for i in seeds:
            for side in sides_to_play:
                players = {side: "candidate", OTHER[side]: baseline}
                if use_search or use_micro_solver or use_movement_search or soviet_opening:
                    outcome, end_round = _run_search_game(i, side)
                else:
                    trees = {OTHER[side]: DecisionTreeOpponent(seed=i)} if baseline == "tree" else {}
                    learners = set(SIDE) - trees.keys()
                    game = episode_v3(i, learners, learners, learners, dt_opponents=trees, use_teacher=False,
                                      legacy_countries={OTHER[side]} if baseline == "v31" else set(),
                                      opponent_opening_bid=((OTHER[side], opening_oil(opponent_oil, i))
                                                            if opponent_oil else None),
                                      patch1_policy=patch1_policy,
                                      on_finish=save_loss if output is not None else None,
                                      observe=measure)
                    answer = None
                    while True:
                        try:
                            cid, features = game.send(answer)
                        except StopIteration as end:
                            outcome, end_round = end.value
                            break
                        answer = numpy_predict(models[players[cid]][cid][features[0]], features)
                for cid, name in players.items():
                    result = "win" if outcome == SIDE[cid] else "loss" if outcome == SIDE[OTHER[cid]] else outcome
                    totals[name][cid][result] += 1
                    if result == "loss" and end_round <= 5:
                        totals[name][cid]["early_loss"] += 1
    finally:
        random.setstate(saved_rng)

    timing = {
        "search_elapsed": search_elapsed,
        "search_calls": search_calls,
        "solver_elapsed": solver_elapsed,
        "solver_calls": solver_calls,
    }
    return totals, losses, losses_by_tile, timing


def compare(
    weights,
    *,
    baseline="pilot",
    pairs=100,
    seed=97000000,
    loss_dir=None,
    workers=1,
    patch1_policy=False,
    use_search=False,
    use_micro_solver=False,
    use_movement_search=False,
    soviet_opening=None,
    opponent_oil=None,
):
    """Swap sides for each seed. Count orders to vacate, regardless of execution."""
    if baseline not in ("pilot", "v31", "v32", "tree") or pairs < 1 or workers < 1:
        raise ValueError("Expected baseline pilot, v31, v32 or tree and positive pairs and workers")
    if opponent_oil is not None and (opponent_oil not in OIL_PROFILES or baseline == "tree" or soviet_opening):
        raise ValueError("Choose high_oil or low_oil with a model baseline and no fixed Soviet opening")
    output = Path(loss_dir) if loss_dir is not None else None
    weights = Path(weights)
    if output is not None:
        digest = hashlib.sha256(weights.read_bytes()).hexdigest()
        output.mkdir(parents=True, exist_ok=False)
    workers = min(workers, pairs)
    # Contiguous chunks and map order preserve the serial ordering of losses and tied tiles.
    jobs = [
        (
            weights,
            baseline,
            range(seed + i * pairs // workers, seed + (i + 1) * pairs // workers),
            output,
            patch1_policy,
            use_search,
            use_micro_solver,
            use_movement_search,
            soviet_opening,
            opponent_oil,
        )
        for i in range(workers)
    ]
    t_start = time.perf_counter()
    if workers == 1:
        chunks = [_play_chunk(jobs[0])]
    else:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(max_workers=workers) as pool:
            chunks = list(pool.map(_play_chunk, jobs))
    wall_s = time.perf_counter() - t_start
    totals, losses, losses_by_tile, timing = chunks[0]
    for stats, records, tiles, tm in chunks[1:]:
        losses.extend(records)
        for cid in SIDE:
            losses_by_tile[cid].update(tiles[cid])
            for name in totals:
                totals[name][cid].update(stats[name][cid])
        for k in timing:
            timing[k] += tm[k]
    if output is not None:
        run = {"weights": weights.name, "sha256": digest, "baseline": baseline, "seed": seed,
               "soviet_policy": "v1.0.7 Patch1" if patch1_policy else "当前策略",
               "opponent_oil": opponent_oil, "soviet_opening": soviet_opening,
               "search": use_search, "micro_solver": use_micro_solver, "movement_search": use_movement_search,
               "pairs": pairs, "losses": losses, "totals": totals, "losses_by_tile": losses_by_tile}
        _write_summary(output, run)
    for name, teams in totals.items():
        for cid, row in teams.items():
            mean = row["iron"] / max(row["production"], 1)
            detail = "" if name == "tree" else (
                f" 守军全调离/受威胁 {row['vacated']}/{row['threatened']} "
                f"生产后平均钢铁 {mean:.2f}，钢铁≥20 的轮次 {row['iron_ge_20']}/{row['production']}")
            print(f"{name} {cid} 胜/负/平/超时 {row['win']}/{row['loss']}/{row['draw']}/{row['timeout']}{detail}")
    info = f"总耗时 {wall_s:.2f}s"
    if timing["search_calls"]:
        info += f" | 均衡搜索 {1000 * timing['search_elapsed'] / timing['search_calls']:.1f}ms/次 ({timing['search_calls']} 次)"
    if timing["solver_calls"]:
        info += f" | 战斗求解 {1000 * timing['solver_elapsed'] / timing['solver_calls']:.2f}ms/次 ({timing['solver_calls']} 次)"
    print(info)
    return totals


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--weights", type=Path, default=Path(__file__).with_name("v32_best.npz"))
    parser.add_argument("--baseline", choices=("v31", "v32", "pilot", "tree"), default="v31")
    parser.add_argument("--pairs", type=int, default=8)
    parser.add_argument("--workers", type=int, default=1, help="Parallel processes for disjoint seed ranges")
    parser.add_argument("--patch1-policy", action="store_true", help="Use Patch1 Soviet strategy for V3.2")
    parser.add_argument("--search", dest="use_search", action="store_true", default=False, help="Enable planning equilibrium search for candidate")
    parser.add_argument("--no-search", dest="use_search", action="store_false")
    parser.add_argument("--micro-solver", dest="use_micro_solver", action="store_true", default=False, help="Enable combat micro-solver for candidate")
    parser.add_argument("--no-micro-solver", dest="use_micro_solver", action="store_false")
    parser.add_argument("--movement-search", dest="use_movement_search", action="store_true", default=False, help="Enable post-reveal movement beam search for candidate")
    parser.add_argument("--no-movement-search", dest="use_movement_search", action="store_false")
    parser.add_argument("--soviet-opening", choices=("sov_r6", "sov_r6_g9"), default=None, help="Play candidate GER against scripted Soviet opening")
    parser.add_argument("--opponent-oil", choices=tuple(OIL_PROFILES), help="Model opponent's first-round bidding style")
    parser.add_argument("--seed", type=int, default=97000000)
    parser.add_argument("--loss-dir", type=Path, help="New directory for summary and candidate loss replays")
    compare(**vars(parser.parse_args()))
