"""V3.3 search distillation. Run with python -m rl.east_v33.train."""

import os

for _name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[_name] = "1"

import argparse
import hashlib
import json
import multiprocessing as mp
import time
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

import numpy as np

from rl.east_v3.env import SIDE

from .opponents import DEFAULT_WEIGHTS, G9_BIDS, GERMAN_OPENINGS, V33_HASH, GermanPlayer, SovietPlayer
from .player import BASE, play
from .search import load
from .tanks import TankPlayer

BASE_HASH = "d53456f44582801bacfb92db74eca2e8eb024647287e7841f48d909bd134f931"
LEVELS = ("strategy", "production")


@lru_cache(maxsize=2)
def models(path):
    return load(path)


def opponent_for(cid, index, pool_name):
    """Keep the original G9 schedule and optionally train both sides against players."""
    if pool_name == "v32" or index % 2 == 0 or (cid == "SOV" and pool_name == "g9"):
        return "v32"
    openings = tuple(G9_BIDS if cid == "GER" else GERMAN_OPENINGS)
    if cid == "SOV" and pool_name == "tanks":
        openings = ("tanks", *openings)
    return openings[(index // 2) % len(openings)]


def game(job):
    path, cid, seed, train, k, width, opponent = job
    try:
        bot = None
        if opponent == "tanks":
            bot = TankPlayer(models(DEFAULT_WEIGHTS), seed)
        elif opponent != "v32":
            controller = SovietPlayer if cid == "GER" else GermanPlayer
            bot = controller(models(DEFAULT_WEIGHTS), seed, opponent)
        outcome, turn, traces, log = play(
            models(path), seed, cid, train=train, k=k, width=width,
            soviet_opponent=bot if cid == "GER" else None,
            german_opponent=bot if cid == "SOV" else None,
        )
    except Exception as exc:
        raise RuntimeError(f"V3.3 game failed: {cid=} {seed=} {opponent=}") from exc
    scores = {r["round"]: r[cid] for r in log if r.get("stage") == "round_eval"}
    data = defaultdict(list)
    for rnd, trace in traces:
        gain = scores.get(rnd + 1, scores[rnd]) - scores[rnd]
        target = 0.85 * outcome * 0.985 ** max(0, turn - rnd) + 0.15 * np.tanh(2.5 * gain)
        for f, a in trace:
            data[f[0]].append((f, a, target))
    return cid, seed, outcome, turn, dict(data)


def update(net, anchor, opt, rows):
    """Reward-weighted imitation of sampled search lines plus a Monte Carlo value target.

    The mixed search distribution is not an on-policy PPO sample. Do not feed
    its log probabilities into the V3.2 importance ratio.
    """
    import torch

    from rl.east_v3.league import DEVICE, batch_features

    f, a, v = zip(*rows)
    inputs = batch_features(f)
    labels = torch.tensor(a, dtype=torch.long, device=DEVICE)
    returns = torch.tensor(v, dtype=torch.float32, device=DEVICE)
    for _ in range(2):
        for idx in torch.randperm(len(rows), device=DEVICE).split(192):
            batch = tuple(x[idx] for x in inputs)
            dist, pred = net(*batch)
            with torch.no_grad():
                reference, _ = anchor(*batch)
            drift = torch.distributions.kl_divergence(reference, dist).mean()
            advantage = (returns[idx] - pred.detach()).clamp(-1, 1)
            policy = -(dist.log_prob(labels[idx]) * advantage.exp()).mean()
            loss = (
                policy
                + 2.0 * drift
                + 0.35 * (pred - returns[idx]).square().mean()
                - 0.003 * dist.entropy().mean()
            )
            opt.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(net.parameters(), 0.5, error_if_nonfinite=True)
            opt.step()


def save(path, nets):
    arrays = {
        f"{level}_{cid}/{name}": tensor.detach().cpu().numpy()
        for (cid, level), net in nets.items()
        for name, tensor in net.state_dict().items()
    }
    assert all(np.isfinite(v).all() for v in arrays.values())
    np.savez(path, **arrays)


def evaluate(pool, path, seed, n, k=5, width=3, pool_name="v32"):
    results = list(
        pool.imap_unordered(
            game,
            [
                (path, c, seed + i, False, k, width, opponent_for(c, i, pool_name))
                for i in range(n)
                for c in SIDE
            ],
        )
    )
    summary = {}
    for c in SIDE:
        counts = Counter(r for country, _, r, _, _ in results if country == c)
        summary[c] = {
            "win": counts[1],
            "loss": counts[-1],
            "draw": counts[0],
            "score": (counts[1] + 0.5 * counts[0]) / n,
        }
    return {
        "summary": summary,
        "results": sorted(r[:4] for r in results),
        "seed": seed,
        "pairs": n,
        "opponent_pool": pool_name,
        "german_opponents": [opponent_for("GER", i, pool_name) for i in range(n)],
        "soviet_opponents": [opponent_for("SOV", i, pool_name) for i in range(n)],
    }


def run(args):
    import copy

    import torch

    from rl.east_v3.league import make_network

    if hashlib.sha256(BASE.read_bytes()).hexdigest() != BASE_HASH:
        raise ValueError("Restore the frozen V3.2 combined-arms weights before running")
    torch.manual_seed(3307)
    root = args.out
    pool_name = args.opponent_pool
    if pool_name != "v32":
        if (root / "v33_best.npz").resolve() == DEFAULT_WEIGHTS.resolve():
            raise ValueError("Choose a separate output directory to keep the original V3.3 frozen")
        if hashlib.sha256(DEFAULT_WEIGHTS.read_bytes()).hexdigest() != V33_HASH:
            raise ValueError("Expected the original V3.3 weights for opening continuation")
    root.mkdir(exist_ok=True, parents=True)
    seed = 136000000
    start = time.monotonic()
    weights = load(BASE)
    nets, anchors, opts = {}, {}, {}
    for c in SIDE:
        for level in LEVELS:
            k = c, level
            net = make_network(level)
            net.load_state_dict({key: torch.from_numpy(a) for key, a in weights[c][level].items()})
            anchors[k] = copy.deepcopy(net).eval().requires_grad_(False)
            # Keep the strategic map representation stable on small batches.
            net.embed.requires_grad_(False)
            net.layers.requires_grad_(False)
            nets[k] = net
            opts[k] = torch.optim.Adam(net.parameters(), lr=6e-6 if level == "strategy" else 1.2e-5)

    def path(step):
        return root / f"step{step:02d}.npz"

    resume = root / "resume.pt"
    step = 0
    g9_start = None
    german_openings_start = None
    if resume.exists():
        ck = torch.load(resume, map_location="cpu", weights_only=True)
        if ck.get("seed") != seed or ck["games"] != args.games or ck["base"] != BASE_HASH:
            raise ValueError("Incompatible V3.3 checkpoint")
        step = ck["step"]
        g9_start = ck.get("g9_start")
        german_openings_start = ck.get("german_openings_start")
        if g9_start is not None and (pool_name == "v32" or ck["soviet_hash"] != V33_HASH):
            raise ValueError("Resume the mixed opponent checkpoint with its original pool")
        if german_openings_start is not None and pool_name != ck.get("opponent_pool", "human"):
            raise ValueError("Resume the German opening checkpoint with its original opponent pool")
        if step > args.steps:
            raise ValueError("Target precedes the current checkpoint")
        for k, net in nets.items():
            net.load_state_dict(ck["nets"][k])
            opts[k].load_state_dict(ck["opts"][k])
        torch.set_rng_state(ck["rng"])
        if ck.get("cuda_rng") is not None and torch.cuda.is_available():
            torch.cuda.set_rng_state(ck["cuda_rng"])
    if not path(step).exists():
        save(path(step), nets)
    if pool_name != "v32" and g9_start is None:
        g9_start = step + 1
    if pool_name in ("human", "tanks") and german_openings_start is None:
        german_openings_start = step + 1
    with mp.get_context("spawn").Pool(args.workers) as pool:
        for i in range(step + 1, args.steps + 1):
            batch = defaultdict(list)
            stats = Counter()
            jobs = [
                (
                    path(i - 1),
                    c,
                    seed + i * 1000 + j,
                    True,
                    3,
                    2,
                    opponent_for(c, (i - 1) * args.games + j, pool_name),
                )
                for j in range(args.games)
                for c in SIDE
            ]
            for cid, _, r, _, data in pool.imap(game, jobs):
                stats[r] += 1
                for level, rows in data.items():
                    batch[cid, level].extend(rows)
            for k, net in nets.items():
                update(net, anchors[k], opts[k], batch[k])
            save(path(i), nets)
            torch.save(
                {
                    "step": i,
                    "seed": seed,
                    "games": args.games,
                    "base": BASE_HASH,
                    "g9_start": g9_start,
                    "german_openings_start": german_openings_start,
                    "opponent_pool": pool_name,
                    "soviet_hash": V33_HASH if g9_start is not None else None,
                    "rng": torch.get_rng_state(),
                    "cuda_rng": torch.cuda.get_rng_state() if torch.cuda.is_available() else None,
                    "nets": {k: n.state_dict() for k, n in nets.items()},
                    "opts": {k: o.state_dict() for k, o in opts.items()},
                },
                root / "resume.tmp",
            )
            (root / "resume.tmp").replace(resume)
            print(
                "step",
                i,
                "games",
                2 * i * args.games,
                dict(stats),
                dict(Counter(job[-1] for job in jobs if job[1] == "GER")),
                {k: len(v) for k, v in batch.items()},
                round(time.monotonic() - start, 1),
                flush=True,
            )
        trials = {}
        checkpoints = {0, args.steps // 2, args.steps}
        # Keep the previous finalists eligible when extending an existing experiment.
        if step:
            checkpoints.update(
                int(p.stem[8:])
                for p in root.glob("validate[0-9]*.json")
                if p.stem[8:].isdigit() and int(p.stem[8:]) <= step
            )
        for i in sorted(checkpoints):
            results = evaluate(pool, path(i), 137000000, args.validation, pool_name=pool_name)
            (root / f"validate{i}.json").write_text(json.dumps(results, indent=2))
            trials[i] = results["summary"]
            print("validation", i, trials[i], flush=True)
        chosen = {c: max(trials, key=lambda i: trials[i][c]["score"]) for c in SIDE}
        selected = {}
        for c, i in chosen.items():
            with np.load(path(i)) as archive:
                selected.update(
                    {key: archive[key] for key in archive.files if key.split("/")[0].endswith("_" + c)}
                )
        best = root / "v33_best.npz"
        np.savez_compressed(best, **selected)
        print("selected", chosen, flush=True)
        results = evaluate(pool, best, args.holdout_seed, args.pairs, pool_name=pool_name)
        results.update(
            selected=chosen, base=BASE_HASH, training_games=args.games * 2 * args.steps,
            g9_start=g9_start, german_openings_start=german_openings_start,
        )
        (root / "holdout.json").write_text(json.dumps(results, indent=2))
        print("holdout", results["summary"], round(time.monotonic() - start, 1), flush=True)
        if args.control:
            control = evaluate(pool, path(0), args.holdout_seed, args.pairs, pool_name=pool_name)
            (root / "search_only.json").write_text(json.dumps(control, indent=2))
            print("search_only", control["summary"], flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path)
    p.add_argument("--opponent-pool", choices=("g9", "v32", "human", "tanks"), default="g9")
    p.add_argument("--workers", type=int, default=6)
    p.add_argument("--steps", type=int, default=12)
    p.add_argument("--games", type=int, default=16)
    p.add_argument("--validation", type=int, default=32)
    p.add_argument("--pairs", type=int, default=100)
    p.add_argument("--holdout-seed", type=int, default=138000000)
    p.add_argument(
        "--control", action="store_true", help="Repeat the holdout using V3.2 weights with V3.3 search"
    )
    args = p.parse_args()
    if args.out is None:
        args.out = Path("dist/v33_" + (args.opponent_pool if args.opponent_pool in ("human", "tanks") else "g9"))
    if min(args.games, args.steps, args.pairs, args.validation, args.workers) < 1 or args.games > 1000:
        p.error("Expected positive budgets and at most 1000 games per side per step")
    if args.steps >= 1000 or args.holdout_seed < 137000000 + args.validation:
        p.error("Training, validation and holdout seeds must not overlap. Use fewer than 1000 steps.")
    run(args)
