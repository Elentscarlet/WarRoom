"""Paired Eastern Front evaluation using the same deterministic NumPy policy as live games."""

from collections import Counter
from pathlib import Path
import random

from .env import CAP, OTHER, SIDE, UnitType, capital_pressure, episode_v3
from .inference import _team, load_team, numpy_predict


def compare(weights, *, baseline="pilot", pairs=100, seed=97000000):
    """Swap sides for each seed. Count orders to vacate, regardless of execution."""
    if baseline not in ("pilot", "v31") or pairs < 1:
        raise ValueError("Expected baseline pilot or v31 and at least one seed")
    models = {
        "candidate": {c: load_team(Path(weights), c) for c in SIDE},
        baseline: {c: load_team(Path(__file__).with_name("v32_pilot.npz"), c)
                   if baseline == "pilot" else _team(c) for c in SIDE},
    }
    totals = {name: {c: Counter() for c in SIDE} for name in models}

    def measure(decision, answer, result):
        state, cid = decision._state, decision._cid
        row = totals[players[cid]][cid]
        if decision._planning:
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

    saved_rng = random.getstate()
    try:
        for i in range(seed, seed + pairs):
            for side in SIDE:
                players = {side: "candidate", OTHER[side]: baseline}
                game = episode_v3(i, set(SIDE), set(SIDE), set(SIDE), use_teacher=False,
                                  legacy_countries={OTHER[side]} if baseline == "v31" else set(),
                                  observe=measure)
                answer = None
                while True:
                    try:
                        cid, features = game.send(answer)
                    except StopIteration as end:
                        outcome, _ = end.value
                        break
                    answer = numpy_predict(models[players[cid]][cid][features[0]], features)
                for cid, name in players.items():
                    result = "win" if outcome == SIDE[cid] else "loss" if outcome == SIDE[OTHER[cid]] else outcome
                    totals[name][cid][result] += 1
    finally:
        random.setstate(saved_rng)

    for name, teams in totals.items():
        for cid, row in teams.items():
            mean = row["iron"] / max(row["production"], 1)
            print(f"{name} {cid} 胜/负/平/超时 {row['win']}/{row['loss']}/{row['draw']}/{row['timeout']} "
                  f"守军全调离/受威胁 {row['vacated']}/{row['threatened']} "
                  f"生产后平均钢铁 {mean:.2f}，钢铁≥20 的轮次 {row['iron_ge_20']}/{row['production']}")
    return totals
