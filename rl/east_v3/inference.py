"""CPU inference for Eastern Front 3.1 and 3.2. No trainer or Torch dependency."""
from functools import lru_cache
from pathlib import Path

import numpy as np

from .env import ADJ, encode_battle, encode_production, planning_steps
from .front import PRIOR_SCALE


def _linear(w, a, k):
    return a @ w[k + ".weight"].T + w[k + ".bias"]


def _silu(a):
    return a / (1.0 + np.exp(-np.clip(a, -40.0, 40.0)))


def numpy_embeddings(w, x):
    """Encode a single map or a batch of search leaves."""
    adj = w["adj"]
    h = _linear(w, x, "embed")
    for i in range(3):
        p = f"layers.{i}."
        z = _linear(w, np.concatenate([h, adj @ h], -1), p + "0")
        z = (z - z.mean(-1, keepdims=True)) / np.sqrt(z.var(-1, keepdims=True) + 1e-5)
        h = h + _silu(z * w[p + "1.weight"] + w[p + "1.bias"])
    return h


def numpy_scores(w, f):
    level, x, actions, target, _, _ = f
    h = numpy_embeddings(w, x)

    ctx = np.broadcast_to(h.mean(0), (len(actions), h.shape[1]))
    z2 = np.concatenate([ctx, target @ h, actions], 1)
    if "policy_heads.0.0.weight" in w:
        stage = int(actions[0, :3].argmax())
        head_p = f"policy_heads.{stage}."
    else:
        head_p = "policy."
    scores = _linear(w, _silu(_linear(w, z2, head_p + "0")), head_p + "2").reshape(-1)
    if level in ("strategy", "production"):
        scores += PRIOR_SCALE * actions[:, -1]
    if not np.isfinite(scores).all():
        raise ValueError("Nonfinite scores in numpy_predict")
    return scores


def numpy_predict(w: dict[str, np.ndarray], f) -> int:
    """Pure-NumPy deterministic argmax inference."""
    return int(numpy_scores(w, f).argmax())


@lru_cache(maxsize=4)
def _team(cid, v32=False):
    if cid not in ("GER", "SOV"):
        raise ValueError("Unsupported country")
    filename = "v32_best.npz" if v32 else "v31_best.npz"
    return load_team(Path(__file__).with_name(filename), cid)


def load_team(path, cid):
    team = {}
    with np.load(path, allow_pickle=False) as archive:
        for level in ("strategy", "battle", "production"):
            prefix = f"{level}_{cid}/"
            weights = {key[len(prefix):]: archive[key] for key in archive.files
                       if key.startswith(prefix) and not key.startswith(prefix + "critic.")}
            if not np.array_equal(weights["adj"], ADJ):
                raise ValueError("Eastern Front map mismatch")
            if level == "strategy" and "policy_heads.2.0.weight" not in weights:
                raise ValueError("Expected three strategy heads")
            team[level] = weights
    return team


def decide(d, last_opp_bid=-1, *, v32=False, search=False, micro_solver=False):
    """Return an answer for the same Decision.submit validation used by other bots.

    Pass `search=True, micro_solver=True` with `v32=True` to enable the exact
    expected-value combat micro-solver and planning equilibrium search.
    Defaults to raw neural V3.2 behavior so callers expecting deterministic
    V3.2 + RailPlan (including V3.3 tests and tournament baselines) stay exact.
    Frozen V3.1 (`v32=False`) is always left untouched.
    """
    cid = d._cid
    team = _team(cid, v32)
    use_search = bool(search)
    use_solver = bool(micro_solver)

    if d._planning:
        if v32 and use_search:
            from .search import equilibrium_plan
            return equilibrium_plan(d._state, cid, last_opp_bid)
        steps = planning_steps(d, last_opp_bid, v32=v32)
        action = None
        while True:
            try:
                _, features = steps.send(action)
            except StopIteration as done:
                return done.value
            action = numpy_predict(team["strategy"], features)
    if d._battle:
        if v32 and use_solver:
            from .combat_solver import solve_battle_stances
            sol = solve_battle_stances(d._state, cid, d._battle["tile_id"])
            return {"stances": sol["stances"]}
        features, plans = encode_battle(d._state, cid, d, v32=v32)
    else:
        features, plans = encode_production(d._state, cid, d, v32=v32)
    return plans[numpy_predict(team[features[0]], features)]
