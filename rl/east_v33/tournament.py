"""Paired round robin on the current Eastern Front rules, without training or API calls."""

import argparse
import csv
import hashlib
import json
import multiprocessing as mp
import os
import random
from functools import lru_cache
from itertools import combinations, permutations
from pathlib import Path
from statistics import mean, stdev
from time import monotonic

from rl.east_v3 import env as e
from rl.east_v3 import inference

from .opponents import DEFAULT_WEIGHTS
from .player import BASE, Player
from .runtime import WEIGHTS
from .search import load

SEARCH = {"v33": WEIGHTS, "v33_orig": DEFAULT_WEIGHTS}
POLICY = {
    "v32": BASE,
    "v31": BASE.with_name("v31_best.npz"),
    "v32_pilot": BASE.with_name("v32_pilot.npz"),
    "v32_v107": Path("dist/archive/training/v32_combined_arms_run/v32_best_prev_v107.npz"),
}
DEFAULT = ["v33", "v33_orig", "v32", "v31", "tree"]
LABEL = {"v33": "V3.3 试玩", "v33_orig": "V3.3 原版", "v32": "V3.2 合成兵种",
         "v31": "V3.1", "tree": "决策树", "v32_pilot": "V3.2 试训", "v32_v107": "V3.2 初版"}
search_models = lru_cache(None)(load)
teams = lru_cache(None)(inference.load_team)


def match(job):
    seed, ger, sov = job
    names = {"GER": ger, "SOV": sov}
    bots = {}
    for country, name in names.items():
        if name in SEARCH:
            stream = seed if country == "GER" else [seed, 1]
            bots[country] = Player(search_models(SEARCH[name]), stream)
        elif name == "tree":
            bots[country] = e.DecisionTreeOpponent.from_preset("balanced", seed=seed)
    learners = set(names) - set(bots)
    legacy = {c for c in learners if names[c] == "v31"}
    game = e.episode_v3(seed, learners, learners, learners, dt_opponents=bots,
                        use_teacher=False, legacy_countries=legacy, limit=40)
    saved = random.getstate()
    try:
        action = None
        while True:
            try:
                cid, features = game.send(action)
            except StopIteration as done:
                outcome, turn = done.value
                if outcome not in ("axis", "allies", "draw", "timeout"):
                    raise ValueError(outcome)
                return seed, ger, sov, outcome, turn
            weights = teams(POLICY[names[cid]], cid)
            action = inference.numpy_predict(weights[features[0]], features)
    finally:
        random.setstate(saved)


def report(folder):
    cfg = json.loads((folder / "config.json").read_text(encoding="utf-8"))
    players = cfg["players"]
    seeds = range(cfg["seed"], cfg["seed"] + cfg["pairs"])
    points = {"axis": 1, "allies": 0, "draw": 0.5, "timeout": 0.5}
    scores = {}
    timeouts = 0
    with (folder / "games.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            key = int(row["seed"]), row["GER"], row["SOV"]
            if key in scores:
                raise ValueError(f"Duplicate game {key}")
            scores[key] = points[row["outcome"]]
            timeouts += row["outcome"] == "timeout"
    if set(scores) != {(s, a, b) for s in seeds for a, b in permutations(players, 2)}:
        raise ValueError("Incomplete round robin or unexpected games")

    def results(a, others):
        ger = [scores[s, a, b] for s in seeds for b in others]
        sov = [1 - scores[s, b, a] for s in seeds for b in others]
        total = ger + sov
        record = " / ".join(str(total.count(x)) for x in (1, 0, 0.5))
        return mean(total), f"{record} | {mean(ger):.2%} | {mean(sov):.2%} | {mean(total):.2%}"

    lines = [
        "# 东线 AI 换边循环赛", "",
        f"共 {len(scores)} 局，每对使用相同的 {len(seeds)} 个种子（{seeds[0]} 至 {seeds[-1]}），"
        f"各执德苏一次。平局和超时各计半分，40 轮上限，超时 {timeouts} 局。", "",
        "使用当前规则和模拟器，各自自由开局。"
        + ("V3.3 使用按国家区分的策略随机数流。" if SEARCH.keys() & set(players) else "")
        + "同种子保证初始骰子随机状态相同，行动不同后掷骰序列可能分叉。", "",
        "| 版本 | 胜 / 负 / 平 | 德国得分率 | 苏联得分率 | 总得分率 |",
        "|---|---:|---:|---:|---:|",
    ]
    totals = {a: results(a, [b for b in players if b != a]) for a in players}
    for a in sorted(players, key=lambda a: -totals[a][0]):
        lines.append(f"| {LABEL[a]} | {totals[a][1]} |")
    lines += ["", "## 两两交手", "",
              "成绩均从左方看。95% 区间用每个种子下两局的平均分计算，采用标准误的正态近似，未做多重比较校正。", "",
              "| 左方 | 右方 | 胜 / 负 / 平 | 执德国 | 执苏联 | 总得分率 | 95% 区间 |",
              "|---|---|---:|---:|---:|---:|---:|"]
    for a, b in combinations(players, 2):
        avg, text = results(a, [b])
        paired = [(scores[s, a, b] + 1 - scores[s, b, a]) / 2 for s in seeds]
        interval = "—"
        if len(paired) > 1:
            margin = 1.96 * stdev(paired) / len(paired)**0.5
            interval = f"{max(0, avg-margin):.1%} 至 {min(1, avg+margin):.1%}"
        lines.append(f"| {LABEL[a]} | {LABEL[b]} | {text} | {interval} |")
    lines += ["", "[逐局记录](games.csv) · [参数与权重校验值](config.json)"]
    (folder / "RESULTS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--players", nargs="+", choices=[*SEARCH, *POLICY, "tree"], default=DEFAULT)
    parser.add_argument("--pairs", type=int, default=100)
    parser.add_argument("--seed", type=int, default=157000000)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--out", type=Path, default=Path("dist/v33_tournament"))
    args = parser.parse_args()
    if len(set(args.players)) != len(args.players) or len(args.players) < 2:
        parser.error("Choose at least two distinct players")
    if min(args.pairs, args.workers) < 1 or args.seed < 0:
        parser.error("Expected positive budgets and a nonnegative seed")
    for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "PYTHONHASHSEED"):
        os.environ[key] = "1"
    hashes = {name: hashlib.sha256(path.read_bytes()).hexdigest()
              for name, path in {**SEARCH, **POLICY}.items() if name in args.players}
    jobs = [(seed, a, b) for seed in range(args.seed, args.seed + args.pairs)
            for a, b in permutations(args.players, 2)]
    args.out.mkdir(parents=True, exist_ok=True)
    start = monotonic()
    with (args.out / "games.csv").open("x", encoding="utf-8", newline="") as f:
        (args.out / "config.json").write_text(json.dumps(
            {**vars(args), "sha256": hashes}, default=str, indent=2), encoding="utf-8")
        writer = csv.writer(f)
        writer.writerow(["seed", "GER", "SOV", "outcome", "round"])
        with mp.get_context("spawn").Pool(args.workers) as pool:
            for i, row in enumerate(pool.imap_unordered(match, jobs), 1):
                writer.writerow(row)
                if i % 20 == 0 or i == len(jobs):
                    f.flush()
                    print(f"{i}/{len(jobs)} games in {monotonic() - start:.1f}s", flush=True)
    report(args.out)


if __name__ == "__main__":
    main()
