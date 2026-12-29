"""Warroom East V3.2 — Autoregressive Masked PPO League with Dedicated 3-Stage Heads."""

from __future__ import annotations

from collections import Counter
import copy
import os
from pathlib import Path
import random
import time

import numpy as np
import torch
from torch import nn
from torch.distributions import Categorical

from server.warroom_server.ai.decision_tree import PROFILES, DecisionTreeOpponent
from .inference import numpy_predict
from .front import PRIOR_SCALE
from .env import (
    ADJ,
    BATTLE_ACT_DIM,
    NODE_DIM,
    OIL_PROFILES,
    OTHER,
    PROD_ACT_DIM,
    SIDE,
    SOVIET_OPENINGS,
    STRAT_ACT_DIM,
    opening_oil,
    rollout_v3,
)


DEVICE = torch.device("cuda" if torch.cuda.is_available() else "cpu")
torch.set_num_threads(1)
if DEVICE.type == "cuda":
    torch.set_float32_matmul_precision("high")

CHECKPOINT_VERSION = 32
LEVELS = ("strategy", "production", "battle")


def _opening_schedule(cid, opponent, seeds, step):
    if opponent in SOVIET_OPENINGS:
        if cid != "GER":
            raise ValueError("Soviet openings require Germany as the learning side")
        return dict.fromkeys(seeds, opponent)
    if cid != "GER" or opponent != "mix":
        return {}
    # Rotate short batches across steps, so even one-game updates see both openings.
    slots = {0: "sov_r6", 4: "sov_r6_g9"}
    return {seed: slots[slot] for i, seed in enumerate(seeds)
            if (slot := ((step - 1) * len(seeds) + i) % 8) in slots}


def _bid_schedule(opponent, seeds, step=None):
    """Keep 3-oil scripted slots 0 and 4 separate from model-planned openings."""
    offset = (step - 1) * len(seeds) if step is not None else 0
    if opponent in OIL_PROFILES:
        return {seed: opening_oil(opponent, seed if step is None else offset + i)
                for i, seed in enumerate(seeds)}
    if opponent != "mix":
        return {}
    slots = {2: "high_oil", 6: "low_oil"}
    return {seed: opening_oil(slots[i % 8], i // 8)
            for i, seed in enumerate(seeds, start=offset) if i % 8 in slots}


ACT_DIMS = {
    "strategy": STRAT_ACT_DIM,
    "production": PROD_ACT_DIM,
    "battle": BATTLE_ACT_DIM,
}
NUM_HEADS = {
    "strategy": 3,   # dedicated heads: 0=pick_unit, 1=pick_dest, 2=pick_bid
    "production": 1,
    "battle": 1,
}
DT_OPPONENTS = tuple(f"dt_{name}" for name in PROFILES)


class Agent(nn.Module):
    def __init__(self, width: int = 128, node_dim: int = NODE_DIM, act_dim: int = STRAT_ACT_DIM, num_heads: int = 1):
        super().__init__()
        self.num_heads = num_heads
        self.register_buffer("adj", torch.tensor(ADJ))
        self.embed = nn.Linear(node_dim, width)
        self.layers = nn.ModuleList(
            nn.Sequential(nn.Linear(width * 2, width), nn.LayerNorm(width), nn.SiLU())
            for _ in range(3)
        )
        if num_heads > 1:
            self.policy_heads = nn.ModuleList(
                nn.Sequential(nn.Linear(2 * width + act_dim, width), nn.SiLU(), nn.Linear(width, 1))
                for _ in range(num_heads)
            )
            self.policy = None
        else:
            self.policy = nn.Sequential(nn.Linear(2 * width + act_dim, width), nn.SiLU(), nn.Linear(width, 1))
            self.policy_heads = None
        self.critic = nn.Sequential(nn.Linear(2 * width, width), nn.SiLU(), nn.Linear(width, 1))

    def forward(self, x, actions, target, mask):
        h = self.embed(x)
        for layer in self.layers:
            h = h + layer(torch.cat([h, self.adj @ h], dim=-1))
        global_ctx = h.mean(1, keepdim=True)
        local = target @ h
        z = torch.cat([global_ctx.expand_as(local), local, actions], -1)
        if self.policy_heads is not None:
            all_logits = torch.stack([head(z).squeeze(-1) for head in self.policy_heads], dim=1)
            stage_idx = actions[:, 0, : self.num_heads].argmax(dim=-1)
            logits = all_logits[torch.arange(z.size(0), device=z.device), stage_idx]
        else:
            logits = self.policy(z).squeeze(-1)
        # Last field was zero padding in V3.1. Same prior as NumPy play.
        if actions.shape[-1] in (STRAT_ACT_DIM, PROD_ACT_DIM):
            logits = logits + PRIOR_SCALE * actions[..., -1]
        logits = logits.masked_fill(~mask, -1e9)
        focus = local.sum(1) / mask.sum(1, keepdim=True).clamp_min(1)
        return Categorical(logits=logits), self.critic(torch.cat([global_ctx[:, 0], focus], -1)).squeeze(-1)


def batch_features(features):
    n = len(features)
    m = max(len(f[2]) for f in features)
    acts = np.zeros((n, m, features[0][2].shape[1]), dtype=np.float32)
    target = np.zeros((n, m, len(ADJ)), dtype=np.float32)
    valid = np.zeros((n, m), dtype=bool)
    for i, f in enumerate(features):
        k = len(f[2])
        acts[i, :k] = f[2]
        target[i, :k] = f[3]
        valid[i, :k] = True
    stacked_x = np.stack([f[1] for f in features])
    return tuple(torch.as_tensor(arr, device=DEVICE) for arr in (stacked_x, acts, target, valid))


@torch.no_grad()
def choose(model, features, deterministic: bool):
    dist, value = model(*batch_features(features))
    a = dist.logits.argmax(1) if deterministic else dist.sample()
    return torch.stack([a.float(), dist.log_prob(a), value], 1).cpu().tolist()


def _tag_round(f) -> int | None:
    tag = f[-1]
    if isinstance(tag, tuple) and len(tag) >= 2:
        return int(tag[1]) if tag[0] == "turn" else int(tag[0])
    return None


def ppo_update(
    model,
    opt,
    paths,
    imitation: float,
    *,
    epochs: int = 3,
    minibatch: int = 256,
    clip_eps: float = 0.15,
    entropy_coef: float = 0.0025,
    crn_groups: list[list[int]] | None = None,
) -> int:
    """Autoregressive-aware GAE + PPO: zero discount within same round, 0.985 discount across rounds.

    When `crn_groups` is supplied (lists of path indices sharing a Common Random Number seed),
    subtracts the group mean terminal return as a paired control-variate baseline.
    """
    path_returns: list[float] = [sum(rec[4] for rec in p) for p in paths]
    group_baselines: dict[int, float] = {}
    if crn_groups:
        for grp in crn_groups:
            if len(grp) >= 2:
                mean_r = sum(path_returns[i] for i in grp) / len(grp)
                for i in grp:
                    group_baselines[i] = mean_r

    data = []
    for p_idx, path in enumerate(paths):
        vnext = gae = 0.0
        next_round = None
        bl_shift = group_baselines.get(p_idx, 0.0)
        for i_step, (f, a, logp, v, r) in enumerate(reversed(path)):
            cur_round = _tag_round(f)
            same_round = (cur_round is not None and next_round is not None and cur_round == next_round)
            gamma = 1.0 if same_round else 0.985
            lam = 0.98 if same_round else 0.95
            r_eff = (r - 0.5 * bl_shift) if i_step == 0 else r
            gae = r_eff + gamma * vnext - v + gamma * lam * gae
            data.append((f, a, logp, gae, gae + v))
            vnext = v
            next_round = cur_round
    if not data:
        return 0
    features, actions, old_logp, adv, returns = zip(*data)
    x = batch_features(features)
    y, old_t, adv_t, ret_t, teacher = [
        torch.as_tensor(arr, device=DEVICE)
        for arr in (actions, old_logp, adv, returns, [f[4] for f in features])
    ]
    adv_t = (adv_t - adv_t.mean()) / (adv_t.std(unbiased=False) + 1e-6)
    for _ in range(epochs):
        for idx in torch.randperm(len(data), device=DEVICE).split(minibatch):
            dist, value = model(*(t[idx] for t in x))
            ratio = (dist.log_prob(y[idx]) - old_t[idx]).exp()
            actor = -torch.minimum(ratio * adv_t[idx], ratio.clamp(1.0 - clip_eps, 1.0 + clip_eps) * adv_t[idx]).mean()
            critic = (value - ret_t[idx]).square().mean()
            label = teacher[idx]
            # During PPO, let bid_head (stage==2) optimize freely from game outcomes without BC anchoring.
            is_bid_step = (x[1][idx, 0, 2] > 0.5) if (model.policy_heads is not None) else torch.zeros_like(label, dtype=torch.bool)
            has_label = (label >= 0) & (~is_bid_step)
            if imitation > 0.0 and has_label.any():
                bc = -(dist.log_prob(label.clamp_min(0)) * has_label).sum() / has_label.sum().clamp_min(1)
            else:
                bc = 0.0
            loss = actor + 0.5 * critic - entropy_coef * dist.entropy().mean() + imitation * bc
            opt.zero_grad(set_to_none=True)
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 0.5, error_if_nonfinite=True)
            opt.step()
    return len(data)


def make_network(level: str) -> Agent:
    return Agent(width=128, node_dim=NODE_DIM, act_dim=ACT_DIMS[level], num_heads=NUM_HEADS[level]).to(DEVICE)


class LeagueV3:
    """Manages 6 independent V3.2 autoregressive checkpoints (`strategy/production/battle` x `GER/SOV`)."""

    def __init__(self, folder: str | Path = "league_v32", seed: int = 306, *, bootstrap: bool = True):
        self.folder = Path(folder)
        self.folder.mkdir(exist_ok=True, parents=True)
        self.seed = seed
        self.models: dict[tuple[str, str], Agent] = {}
        self.opt: dict[tuple[str, str], torch.optim.Optimizer] = {}
        self.steps: dict[tuple[str, str], int] = {}
        self.warmed: set[tuple[str, str]] = set()
        self.pool: dict[tuple[str, str], list[dict]] = {}
        torch.manual_seed(seed)

        self.reference = {}
        with np.load(Path(__file__).with_name("v31_best.npz"), allow_pickle=False) as data:
            for level in LEVELS:
                for cid in SIDE:
                    net = make_network(level)
                    weights = {key: torch.from_numpy(data[f"{level}_{cid}/{key}"]) for key in net.state_dict()}
                    if not np.array_equal(weights["adj"].numpy(), ADJ):
                        raise ValueError("V3.1 board mismatch")
                    net.load_state_dict(weights)
                    net.legacy = True
                    self.reference[level, cid] = net.eval().requires_grad_(False)

        for level in LEVELS:
            for cid in SIDE:
                k = (level, cid)
                net = make_network(level)
                if bootstrap:
                    net.load_state_dict(self.reference[k].state_dict())
                    self.warmed.add(k)
                lr = 3.0e-5 if level == "strategy" else 6.0e-5
                opt = torch.optim.Adam(net.parameters(), lr=lr)
                self.models[k] = net
                self.opt[k] = opt
                self.steps[k] = 0
                self.pool[k] = []
                if self.file(k).exists():
                    ck = torch.load(self.file(k), map_location="cpu", weights_only=True)
                    if ck.get("version") != CHECKPOINT_VERSION or ck["key"] != k or ck["seed"] != seed:
                        raise ValueError(f"Checkpoint mismatch in {self.file(k)} (expected version={CHECKPOINT_VERSION})")
                    net.load_state_dict(ck["weights"])
                    opt.load_state_dict(ck["opt"])
                    self.steps[k] = int(ck["step"])
                    if ck.get("warmed"):
                        self.warmed.add(k)
                    self.pool[k] = list(ck.get("history") or [])
        print("V3.2 device", DEVICE, "steps", self.steps, flush=True)

    def file(self, k: tuple[str, str]) -> Path:
        return self.folder / f"east_v32_{k[0]}_{k[1]}.pt"

    def save(self, k: tuple[str, str], target_path: Path | None = None) -> None:
        f = target_path or self.file(k)
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        torch.save(
            {
                "version": CHECKPOINT_VERSION,
                "key": k,
                "seed": self.seed,
                "node_dim": NODE_DIM,
                "act_dim": ACT_DIMS[k[0]],
                "num_heads": NUM_HEADS[k[0]],
                "weights": self.models[k].state_dict(),
                "opt": self.opt[k].state_dict(),
                "step": self.steps[k],
                "history": self.pool[k],
                "warmed": k in self.warmed,
            },
            tmp,
        )
        os.replace(tmp, f)

    def save_best_team(self, cid: str) -> None:
        best_dir = self.folder / "best"
        for lvl in LEVELS:
            k = (lvl, cid)
            self.save(k, best_dir / f"east_v32_{lvl}_{cid}.pt")

    def export_npz(self, path: str | Path, cids: tuple[str, ...] = ("GER", "SOV"), *, best=False) -> str:
        arrays = {}
        for cid in cids:
            team = self.team(cid)
            if best:
                selected, _ = self._build_opponent(cid, "best", random.Random(self.seed))
                if not any(getattr(net, "legacy", False) for net in selected.values()):
                    team = selected
            for level in LEVELS:
                k = (level, cid)
                for name, tensor in team.get(k, self.models[k]).state_dict().items():
                    arrays[f"{level}_{cid}/{name}"] = tensor.detach().cpu().numpy()
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        np.savez(out, **arrays)
        return str(out)

    def warmup(self, games: int = 24, epochs: int = 10, cid: str = "GER") -> None:
        """Warm-start fresh V3.2 policies with stage-balanced Behavior Cloning (upsampling pick_bid)."""
        fresh = [k for k in self.models if k[1] == cid and not self.steps[k] and k not in self.warmed]
        if not fresh:
            return
        demos: dict[tuple[str, str], list] = {k: [] for k in fresh}

        def teacher_chooser(k, features, _det):
            if k in demos:
                demos[k].extend(f for f in features if f[4] >= 0 and len(f[2]) > 1)
            return [(max(0, f[4]), 0.0, 0.0) for f in features]

        enemy = OTHER[cid]
        presets = tuple(PROFILES.keys())

        def dt_factory(seed):
            preset = presets[seed % len(presets)]
            return {enemy: DecisionTreeOpponent.from_preset(preset, seed=seed, epsilon=0.15)}

        controllers = {(lvl, cid): (lvl, cid) for lvl in LEVELS}
        for first in range(0, games, 16):
            seeds = range(50000000 + first, 50000000 + min(first + 16, games))
            rollout_v3(
                seeds,
                controllers,
                ("strategy", cid),
                teacher_chooser,
                dt_opponents_factory=dt_factory,
                deterministic=True,
                use_teacher=True,
                limit=20,
            )

        for k, data in demos.items():
            if not data:
                print("V3.2 warmup: no samples for", k, flush=True)
                continue
            net, opt = self.models[k], self.opt[k]
            # Use slightly higher warmup LR (4e-4) then restore PPO LR after BC completes.
            orig_lrs = [pg["lr"] for pg in opt.param_groups]
            for pg in opt.param_groups:
                pg["lr"] = 4.0e-4

            train_data = list(data)
            if k[0] == "strategy":
                # Balance the 3 heads: pick_bid occurs 1x/turn vs ~7x/turn for unit & dest.
                bids = [f for f in data if f[2][0, 2] > 0.5]
                if bids:
                    repeat = min(10, max(1, (len(data) // 3) // len(bids)))
                    train_data.extend(bids * repeat)

            torch.manual_seed(self.seed + list(self.models).index(k))
            final_ce = 0.0
            for _ in range(epochs):
                order = torch.randperm(len(train_data)).tolist()
                for i in range(0, len(train_data), 256):
                    fs = [train_data[j] for j in order[i:i + 256]]
                    dist, _ = net(*batch_features(fs))
                    labels = torch.tensor([f[4] for f in fs], device=DEVICE)
                    loss = -dist.log_prob(labels).mean()
                    opt.zero_grad(set_to_none=True)
                    loss.backward()
                    nn.utils.clip_grad_norm_(net.parameters(), 1.0, error_if_nonfinite=True)
                    opt.step()
                    final_ce = float(loss.item())

            for pg, lr0 in zip(opt.param_groups, orig_lrs):
                pg["lr"] = lr0

            if k[0] == "strategy":
                with torch.no_grad():
                    stage_ces = []
                    for s_idx, s_name in ((0, "unit"), (1, "dest"), (2, "bid")):
                        sub = [f for f in data if f[2][0, s_idx] > 0.5][:512]
                        if sub:
                            d_sub, _ = net(*batch_features(sub))
                            lbl = torch.tensor([f[4] for f in sub], device=DEVICE)
                            stage_ces.append(f"{s_name}={(-d_sub.log_prob(lbl).mean().item()):.3f}")
                print("V3.2 warmup", k, len(data), "samples, CE:", ", ".join(stage_ces), flush=True)
            else:
                print("V3.2 warmup", k, len(data), "samples, final CE", round(final_ce, 4), flush=True)

            self.warmed.add(k)
            self.save(k)

    def _build_opponent(self, enemy: str, mode: str, rng: random.Random):
        if mode in OIL_PROFILES:
            return self._build_opponent(enemy, "current", rng)
        if mode in SOVIET_OPENINGS:
            if enemy != "SOV":
                raise ValueError("Soviet openings require Germany as the learning side")
            # The opening overrides only turn-one planning. Use our current team
            # for battles, production and subsequent turns, with the usual fallback.
            return self._build_opponent(enemy, "current", rng)
        if mode == "dt_easy":
            return {}, lambda seed: {enemy: DecisionTreeOpponent.from_preset("economy_macro", seed=seed, epsilon=0.35)}
        if mode.startswith("dt_"):
            preset = mode[3:]
            eps = 0.1 if preset == "balanced" else 0.05
            return {}, lambda seed: {enemy: DecisionTreeOpponent.from_preset(preset, seed=seed, epsilon=eps)}
        if mode == "v31":
            return {k: m for k, m in self.reference.items() if k[1] == enemy}, None
        if mode == "best":
            files = {l: self.folder / "best" / self.file((l, enemy)).name for l in LEVELS}
            if not all(p.exists() for p in files.values()):
                return self._build_opponent(enemy, "v31", rng)
            team = {}
            for level, path in files.items():
                ck = torch.load(path, map_location="cpu", weights_only=True)
                k = level, enemy
                if ck["version"] != CHECKPOINT_VERSION or ck["key"] != k:
                    raise ValueError(f"Incompatible opponent: {path}")
                m = copy.deepcopy(self.models[k]).eval().requires_grad_(False)
                m.load_state_dict(ck["weights"])
                team[k] = m
            return team, None
        if mode == "pool":
            # A checkpoint is usable only when all three decision levels reached it.
            def snapshot_steps(k):
                steps = [1] + list(range(4, self.steps[k] + 1, 4))
                return dict(zip(steps[-16:], self.pool[k]))
            banks = {l: snapshot_steps((l, enemy)) for l in LEVELS}
            common = sorted(set.intersection(*(set(b) for b in banks.values())))
            if not common:
                return self._build_opponent(enemy, "v31", rng)
            version = rng.choice(common)
            team = {}
            for level in LEVELS:
                k = level, enemy
                m = copy.deepcopy(self.models[k]).requires_grad_(False).eval()
                m.load_state_dict(banks[level][version])
                team[k] = m
            return team, None
        if mode == "current":
            team = self.team(enemy)
            return (team, None) if len(team) == len(LEVELS) else self._build_opponent(enemy, "v31", rng)
        raise ValueError(f"Unknown V3.2 opponent mode: {mode!r}")

    def team(self, cid: str) -> dict[tuple[str, str], Agent]:
        out = {}
        for lvl in LEVELS:
            k = (lvl, cid)
            if self.steps[k] > 0 or k in self.warmed:
                out[k] = self.models[k]
        return out

    def train(
        self,
        level: str,
        cycles: int = 1,
        games: int = 16,
        cid: str = "GER",
        opponent: str = "mix",
        *,
        combat_mode: str = "stochastic",
        use_crn: bool = False,
        use_micro_solver: bool = False,
        rao_blackwell: bool = False,
    ):
        if level not in LEVELS or not 1 <= games <= 256 or cid not in SIDE:
            raise ValueError("Invalid V3.2 training options")
        k = (level, cid)
        schedule = ("current", "v31", "pool", "current", "best", "pool", "current", "best")
        for _ in range(cycles):
            step = self.steps[k] + 1
            seed = self.seed + step * 512 + (cid == "SOV") * 256 + LEVELS.index(level) * 10000000
            torch.manual_seed(seed)
            rng = random.Random(seed)
            enemy = OTHER[cid]
            mode = schedule[(step - 1) % len(schedule)] if opponent == "mix" else opponent
            opp_nets, dt_factory = self._build_opponent(enemy, mode, rng)
            # Paired trajectories share their seed, opening and price.
            seeds = range(seed, seed + (max(1, games // 2) if use_crn else games))
            openings = _opening_schedule(cid, opponent, seeds, step)
            bids = _bid_schedule(opponent, seeds, step)
            active = self.team(cid)
            active[k] = self.models[k]
            active.update(opp_nets)
            t0 = time.perf_counter()
            imitation = 0.0
            crn_groups = None
            if use_crn:
                paths_all = []
                stats_all = Counter()
                crn_groups = []
                # Run paired CRN rollouts per seed so identical dice streams compare two stochastic trajectories
                p1, s1 = rollout_v3(
                    seeds, active, k, choose,
                    dt_opponents_factory=dt_factory, soviet_openings=openings, opponent_bids=bids,
                    deterministic=False, use_teacher=(imitation > 0.0),
                    combat_mode=combat_mode, use_micro_solver=use_micro_solver,
                    use_crn=True, rao_blackwell_battle_reward=rao_blackwell,
                )
                p2, s2 = rollout_v3(
                    seeds, active, k, choose,
                    dt_opponents_factory=dt_factory, soviet_openings=openings, opponent_bids=bids,
                    deterministic=False, use_teacher=(imitation > 0.0),
                    combat_mode=combat_mode, use_micro_solver=use_micro_solver,
                    use_crn=True, rao_blackwell_battle_reward=rao_blackwell,
                )
                paths_all.extend(p1)
                paths_all.extend(p2)
                stats_all.update(s1)
                stats_all.update(s2)
                n_pair = min(len(p1), len(p2))
                for i in range(n_pair):
                    crn_groups.append([i, len(p1) + i])
                paths, stats = paths_all, dict(stats_all)
            else:
                paths, stats = rollout_v3(
                    seeds,
                    active,
                    k,
                    choose,
                    dt_opponents_factory=dt_factory,
                    soviet_openings=openings,
                    opponent_bids=bids,
                    deterministic=False,
                    use_teacher=(imitation > 0.0),
                    combat_mode=combat_mode,
                    use_micro_solver=use_micro_solver,
                    use_crn=False,
                    rao_blackwell_battle_reward=rao_blackwell,
                )
            is_strat = (level == "strategy")
            n = ppo_update(
                self.models[k],
                self.opt[k],
                paths,
                imitation,
                epochs=3,
                clip_eps=0.15 if is_strat else 0.20,
                entropy_coef=0.0025 if is_strat else 0.008,
                crn_groups=crn_groups,
            )
            if not n:
                raise RuntimeError("No decisions collected during V3.2 rollout")
            self.steps[k] = step
            if step == 1 or step % 4 == 0:
                self.pool[k].append({name: w.detach().cpu().clone() for name, w in self.models[k].state_dict().items()})
                self.pool[k] = self.pool[k][-16:]
            self.save(k)
            repeats = 2 if use_crn else 1
            opening_info = f" openings={dict(Counter(list(openings.values()) * repeats))}" if openings else ""
            if bids:
                opening_info += f" opponent_bids={dict(Counter(list(bids.values()) * repeats))}"
            print(f"V3.2 {level:10s} {cid} step={step:2d} opp={mode:16s}{opening_info} {stats} {n:5d} dec {time.perf_counter()-t0:.2f}s", flush=True)

    def evaluate(self, cid: str = "GER", n: int = 32, opponent: str = "v31", seed: int = 94000000) -> dict:
        rng = random.Random(seed)
        enemy = OTHER[cid]
        opp_nets, dt_factory = self._build_opponent(enemy, opponent, rng)
        active = {**self.team(cid), **opp_nets}
        counts = Counter()
        for first in range(seed, seed + n, 16):
            seeds = range(first, min(first + 16, seed + n))
            _, stats = rollout_v3(
                seeds,
                active,
                ("strategy", cid),
                choose,
                dt_opponents_factory=dt_factory,
                soviet_openings=_opening_schedule(cid, opponent, seeds, 1),
                opponent_bids=_bid_schedule(opponent, seeds),
                deterministic=True,
                use_teacher=False,
            )
            counts.update(stats)
        return dict(counts)
