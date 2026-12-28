"""V3.3 experiment adapter. V3.2 remains the unmodified gameplay opponent."""

import random
from pathlib import Path

import numpy as np

from rl.east_v3 import env as e
from rl.east_v3 import inference as v32
from server.warroom_server.ai import manager
from server.warroom_server.game import combat_session as rules

from .micro import best_hit, solve_stances
from .search import beam, plan, prob

BASE = Path(e.__file__).with_name("v32_best.npz")


class Player:
    def __init__(self, models, seed, *, train=False, k=5, width=3):
        self.models, self.rng = models, np.random.default_rng(seed)
        self.train, self.k, self.width = train, k, width
        self.last_bid = -1
        self.traces = []

    def policy(self, engine, d):
        cid = d._cid
        trace = []
        if d._planning:
            answer, trace, _ = plan(d._state, cid, self.models, self.rng, self.k, self.last_bid)
        elif d._battle:
            answer = solve_stances(d)
        else:
            features, plans = e.encode_production(d._state, cid, d)
            p = prob(v32.numpy_scores(self.models[cid]["production"], features).astype(float))
            index = int(self.rng.choice(len(p), p=p)) if self.train else int(p.argmax())
            answer, trace = plans[index], [(features, index)]
        result = d.submit(engine, answer)
        if self.train and trace:
            self.traces.append((d._state.round_state.round_number, trace))
        return answer, result

    def act(self, engine, cid, *, on_offline=None):
        state = engine.state
        phase = state.round_state.phase
        if phase == e.Phase.PLANNING and state.turn_order_picker_queue:
            self.last_bid = state.planning_bids[e.OTHER[cid]]
        if (
            phase == e.Phase.MOVEMENT
            and 0 <= state.movement_turn_index < len(state.turn_order)
            and state.turn_order[state.movement_turn_index] == cid
        ):
            actor = state.round_state.officers.scheduler
            for index, path, leave, cancel in beam(state, cid, self.models[cid]["strategy"], self.width):
                if cancel:
                    engine.skip_movement_order(actor, cid, index)
                else:
                    engine.execute_movement_order(actor, cid, index, path=path, leave_by_tile=leave)
            return
        if phase == e.Phase.COMBAT:
            for tid, s in state.combat_sessions.items():
                if cid not in s["participants"] or s["stage"] not in ("air", "surface"):
                    continue
                escort = s.get("pending_escort_target")
                if escort:
                    if escort["side"] == e.SIDE[cid]:
                        if best_hit(s, e.OTHER[cid]) == "escort":
                            engine.combat_assign_hit(
                                cid, tid, escort["color"], "CR", "护航", actor_country_id=cid
                            )
                        else:
                            engine.combat_decline_escort(cid, tid)
                        engine.combat_auto_roll(tid)
                    return
                hits = s["pending_hits"][e.SIDE[e.OTHER[cid]]]
                color = next((k for k in rules.COLORS if hits.get(k)), None)
                if color:
                    tok = best_hit(s, cid)
                    engine.combat_assign_hit(
                        tok["country_id"],
                        tid,
                        color,
                        tok["troop"],
                        tok["stance"],
                        actor_country_id=cid,
                        unit_id=tok["unit_id"],
                    )
                    engine.combat_auto_roll(tid)
                    return
        manager._step(engine, cid, on_offline=on_offline, apply_policy=self.policy, adaptive=True)


def play(models, seed, cid, *, train=False, k=5, width=3, limit=40,
         soviet_opponent=None, german_opponent=None):
    """Collect only the learner's traces, against V3.2 or a scripted opponent."""
    enemy = e.OTHER[cid]
    if (soviet_opponent is not None and enemy != "SOV") or (german_opponent is not None and enemy != "GER"):
        raise ValueError("Scripted openings must be assigned to the opposing country")
    opponent = german_opponent if enemy == "GER" else soviet_opponent
    # Match the independent Soviet stream in openings.match without changing old V3.2 fixtures.
    stream = [seed, 1] if german_opponent is not None else seed
    player = Player(models, stream, train=train, k=k, width=width)
    bots = {cid: player}
    if opponent is not None:
        if opponent.country != enemy:
            raise ValueError("Opening opponent country mismatch")
        bots[enemy] = opponent
    learners = set(e.SIDE) - set(bots)
    logs = []
    before = random.getstate()
    try:
        g = e.episode_v3(
            seed,
            learners,
            learners,
            learners,
            dt_opponents=bots,
            opening_plans=opponent.plans if opponent is not None else None,
            ledger=logs,
            use_teacher=False,
            limit=limit,
        )
        action = None
        while True:
            try:
                owner, f = g.send(action)
            except StopIteration as end:
                outcome, rounds = end.value
                break
            assert owner == enemy
            action = v32.numpy_predict(v32._team(enemy, True)[f[0]], f)
    finally:
        random.setstate(before)
    result = 1 if outcome == e.SIDE[cid] else -1 if outcome == e.SIDE[enemy] else 0
    return result, rounds, player.traces, logs
