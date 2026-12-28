"""Paired evaluations of German or Soviet player openings."""

import os

for _name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[_name] = "1"

import argparse
import hashlib
import json
import multiprocessing as mp
import random
from collections import Counter
from functools import lru_cache
from pathlib import Path

from rl.east_v3 import env as e
from rl.east_v3 import inference as v32

from .opponents import DEFAULT_WEIGHTS, G9_BIDS, GERMAN_OPENINGS, GermanPlayer, SovietPlayer, opening
from .player import BASE
from .search import load
from .tanks import TankPlayer
from .train import BASE_HASH


@lru_cache(maxsize=1)
def _models(path):
    return load(path)


def match(job):
    version, name, seed, weights, *continuation = job
    soviet = continuation[0] if continuation else "v32"
    plans = opening(name)
    side = next(iter(plans), continuation[1] if len(continuation) > 1 else "SOV")
    row = {"germany": version, "soviet": soviet, "opening": name, "side": side, "seed": seed}

    def observe(s):
        if s.round_state.round_number == 1 and not s.game_winner:
            if "first" in row or not s.movement_order_states or s.round_state.phase == e.Phase.MOVEMENT:
                return
            row.update(first=s.turn_order[0], bids=s.planning_bids)
            moves = [m for m in s.movement_log if m["country_id"] == side]
            if plans and [m["order_index"] for m in moves] != list(range(len(plans[side]["orders"]))):
                raise RuntimeError(f"{side} opening was reordered or incomplete: {moves}")
            if plans and any(
                (a["unit_id"], a["to_tile_id"]) != (b["unit_id"], b["to_tile_id"])
                for a, b in zip(s.planning_orders[side], plans[side]["orders"], strict=True)
            ):
                raise RuntimeError(f"Scripted {side} orders changed")
            row["failed"] = []
            for move in moves:
                i = move["order_index"]
                order = s.planning_orders[side][i]
                if (
                    s.movement_order_states[side][i] != "moved"
                    or move.get("to_tile_id") != order["to_tile_id"]
                ):
                    row["failed"].append(order["unit_id"])
            row["german_targets"] = [o["to_tile_id"] for o in s.planning_orders["GER"]]
            row["soviet_targets"] = [o["to_tile_id"] for o in s.planning_orders["SOV"]]
        elif "owners" not in row:
            row["owners"] = {
                t: next((c for c in e.SIDE if t in s.countries[c].tile_ids), None) for t in ("R4", "R5", "R6", "G9")
            }

    prior = random.getstate()
    try:
        bots = {}
        if version == "tanks":
            if "GER" in plans:
                raise ValueError("Tank strategy replaces German scripted orders")
            bots["GER"] = TankPlayer(_models(weights), seed)
        elif version == "v33":
            bots["GER"] = GermanPlayer(_models(weights), seed, name if side == "GER" else "free")
        if soviet == "v33":
            bots["SOV"] = SovietPlayer(_models(weights), seed, name if side == "SOV" else "free")
        learners = set(e.SIDE) - set(bots)
        game = e.episode_v3(
            seed,
            learners,
            learners,
            learners,
            dt_opponents=bots,
            use_teacher=False,
            opening_plans=plans,
            observe_state=observe,
        )
        action = None
        while True:
            try:
                cid, f = game.send(action)
            except StopIteration as finished:
                row["outcome"], row["round"] = finished.value
                break
            action = v32.numpy_predict(v32._team(cid, True)[f[0]], f)
    finally:
        random.setstate(prior)
    if "owners" not in row or "first" not in row or (plans and row["bids"][side] != plans[side]["oil_bid"]):
        raise RuntimeError(f"Missing first round: {row}")
    return row


def summarize(rows):
    return {
        "games": len(rows),
        "outcomes": dict(Counter(r["outcome"] for r in rows)),
        "sov_first": sum(r["first"] == "SOV" for r in rows),
        "ger_first": sum(r["first"] == "GER" for r in rows),
        "soviet_bids": dict(Counter(r["bids"]["SOV"] for r in rows)),
        "german_bids": dict(Counter(r["bids"]["GER"] for r in rows)),
        "all_arrived": sum(not r["failed"] for r in rows),
        "failed_units": dict(Counter(u for r in rows for u in r["failed"])),
        "sov_control_after_round_one": {
            t: sum(r["owners"][t] == "SOV" for r in rows) for t in ("R6", "R5", "G9")
        },
        "ger_control_after_round_one": {
            t: sum(r["owners"][t] == "GER" for r in rows) for t in ("R4", "R5", "R6", "G9")
        },
        "german_target_games": dict(Counter(t for r in rows for t in sorted(set(r["german_targets"])))),
    }


def run(args):
    if hashlib.sha256(BASE.read_bytes()).hexdigest() != BASE_HASH:
        raise ValueError("Restore frozen V3.2 before evaluation")
    report = {
        "v32": BASE_HASH,
        "v33": hashlib.sha256(args.weights.read_bytes()).hexdigest(),
        "soviet": args.soviet,
        "side": args.side,
        "orders": {name: opening(name)[args.side] for name in args.openings if name != "free"},
        "summary": {},
        "results": [],
    }
    with mp.get_context("spawn").Pool(args.workers) as pool:
        for version in args.germany:
            for name in args.openings:
                jobs = [
                    (version, name, i, args.weights, args.soviet, args.side)
                    for i in range(args.seed, args.seed + args.games)
                ]
                rows = pool.map(match, jobs, chunksize=2)
                summary = summarize(rows)
                print(version, name, summary, flush=True)
                report["summary"][f"{version}_{name}"] = summary
                report["results"].extend(rows)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--weights", type=Path, default=DEFAULT_WEIGHTS)
    p.add_argument("--seed", type=int, default=140000000)
    p.add_argument("--games", type=int, default=100)
    p.add_argument("--workers", type=int, default=6)
    p.add_argument("--side", choices=("GER", "SOV"), default="SOV", help="Country using the human opening")
    p.add_argument("--soviet", choices=("v32", "v33"), default="v32")
    p.add_argument("--germany", nargs="+", choices=("v32", "v33", "tanks"), default=("v32", "v33"))
    p.add_argument("--openings", nargs="+")
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    if "tanks" in args.germany and args.side == "GER":
        p.error("Use --side SOV when Germany plays the tank strategy")
    choices = ("free", *GERMAN_OPENINGS) if args.side == "GER" else ("free", "r6", *G9_BIDS)
    if not args.openings:
        args.openings = choices
    elif not set(args.openings) <= set(choices):
        p.error(f"Choose {args.side} openings from {choices}")
    if args.out is None:
        prefix = "tanks" if "tanks" in args.germany else "german" if args.side == "GER" else "continuation"
        args.out = Path(f"dist/v33_openings/{prefix}_{args.soviet}.json")
    if min(args.games, args.workers) < 1 or args.seed < 0:
        p.error("Expected positive budgets and a nonnegative seed")
    run(args)
