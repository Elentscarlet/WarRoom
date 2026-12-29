"""Colab V3.2 entry points: resume, warmup, train_to (with best-checkpoint tracking), benchmark, export."""

from __future__ import annotations

import os
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import zipfile

from .env import OIL_PROFILES, SOVIET_OPENINGS
from .league import LEVELS, LeagueV3


STARTER_DIR = Path(__file__).resolve().parent / "starters"


def resume(destination: str | Path, *, seed: int = 306) -> LeagueV3:
    folder = Path(destination).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    if STARTER_DIR.is_dir():
        for cid in ("GER", "SOV"):
            for level in LEVELS:
                name = f"east_v32_{level}_{cid}.pt"
                src = STARTER_DIR / name
                dst = folder / name
                if src.exists() and not dst.exists():
                    tmp = dst.with_suffix(".init")
                    shutil.copyfile(src, tmp)
                    os.replace(tmp, dst)
    return LeagueV3(folder, seed=seed)


def train_to(
    league: LeagueV3,
    *,
    target: int = 24,
    games: int = 32,
    warmup_games: int = 32,
    adapt_soviet: bool = True,
    eval_every: int = 4,
) -> None:
    """Warm up fresh models then run resumable PPO training up to `target` steps per model."""
    league.warmup(games=warmup_games, epochs=10, cid="GER")
    if adapt_soviet:
        league.warmup(games=warmup_games, epochs=10, cid="SOV")

    # Compare both countries against the same fixed benchmark across restarts.
    scores = league.folder / "scores.json"
    best = json.loads(scores.read_text(encoding="utf8")) if scores.exists() else {}

    def _maybe_save_best(cid: str, step_num: int):
        counts = league.evaluate(cid=cid, n=32, opponent="v31", seed=94100000)
        score = (counts.get("win", 0) + 0.5 * counts.get("draw", 0)) / 32.0
        tag = ""
        if score > best.get(cid, {}).get("score", -1.0):
            league.save_best_team(cid)
            best[cid] = {"score": score, "step": step_num}
            tmp = scores.with_suffix(".tmp")
            tmp.write_text(json.dumps(best), encoding="utf8")
            os.replace(tmp, scores)
            tag = " [NEW BEST]"
        print(f"  >> {cid} @step={step_num}: vs frozen V3.1 {counts} score={score:.1%}{tag}", flush=True)

    # Seed the best-opponent pool with the pilot before the first PPO round.
    if eval_every > 0:
        for cid in (("GER", "SOV") if adapt_soviet else ("GER",)):
            steps = {league.steps[level, cid] for level in LEVELS}
            if cid not in best and len(steps) == 1 and min(steps) > 0:
                _maybe_save_best(cid, min(steps))

    for step in range(1, target + 1):
        for cid in (("GER", "SOV") if adapt_soviet else ("GER",)):
            ran = False
            for level in LEVELS:
                if league.steps[level, cid] < step:
                    league.train(level, games=games, cid=cid)
                    ran = True
            if ran and eval_every > 0 and (step % eval_every == 0 or step == target):
                _maybe_save_best(cid, step)


def benchmark(league: LeagueV3, *, cid: str = "GER", n: int = 32, seed: int = 94000000) -> dict:
    report = {}
    opponents = ("v31", "best", "current", "pool", "dt_balanced", *OIL_PROFILES)
    if cid == "GER":
        opponents += tuple(SOVIET_OPENINGS)
    for opp in opponents:
        counts = league.evaluate(cid=cid, n=n, opponent=opp, seed=seed)
        report[opp] = counts
        print(f"V3.2 {cid} vs {opp:16s} {counts} win rate {counts.get('win', 0) / n:.1%}", flush=True)
    return report


def export(league: LeagueV3, path: str | Path) -> str:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=2) as z:
        with TemporaryDirectory() as tmp:
            weights = league.export_npz(Path(tmp) / "v32_best.npz", best=True)
            z.write(weights, "v32_best.npz")
        for k in league.models:
            f = league.file(k)
            if f.exists():
                z.write(f, f.name)
        best_dir = league.folder / "best"
        if best_dir.is_dir():
            for pt in sorted(best_dir.glob("east_v32_*.pt")):
                z.write(pt, f"best/{pt.name}")
        scores = league.folder / "scores.json"
        if scores.exists():
            z.write(scores, scores.name)
    return str(out)
