"""Exact expected-value combat micro-solver, zero-sum stance equilibrium, and tactical solvers.

Pure Python + NumPy (zero PyTorch dependency). Respects exact War Room D12 rules
from `server.warroom_server.game.combat_session`:
  - yellow=4/12 (inf, SS), blue=3/12 (art, CR), green=2/12 (arm, CV, ftr),
    red=1/12 (bmr, BB), white=1/12 (hp==1 only, excl. SS & inf-进攻), black=1/12 (wildcard).
  - Stage order: air -> bombing -> surface. Total dice per side computed once per stage
    (capped at MAX_DICE_PER_STAGE=30; +2 naval port support on sea).
  - surface_advantage cancels enemy black & white dice in surface stage.
  - COLORS hit-resolution order: yellow -> blue -> green -> red -> black -> white.
  - Post-combat: hp==2 of max_hp==3 auto-heals; SS hp==1 crash-dives and survives;
    hp==1 of max_hp>=2 (non-SS) dies unless repaired for 1 resource (free with port support).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
from functools import lru_cache
from itertools import combinations, product
from math import comb, exp, tanh
from typing import Mapping

import numpy as np

from server.warroom_server.game.combat_session import (
    COLORS,
    DICE_FACES,
    LAND_SLOTS,
    MAX_DICE_PER_STAGE,
    OCEAN_SLOTS,
    _BOMB_RESOURCES,
    _BOMB_TROOPS,
    _SLOT_STATS,
    _apply_bomb_token,
    _apply_post_combat_auto_repairs,
    _can_hit_token,
    _has_escortable_capital,
    _has_port_support,
    _side_of,
)
from server.warroom_server.game.economy import _production as _tile_production
from server.warroom_server.game.morale import CASUALTY_POINTS
from .front import GROUND, _front_value, build_value


# ---------------------------------------------------------------------------
# Constants & economic/tactical unit values
# ---------------------------------------------------------------------------

UNIT_VALUE: dict[str, float] = {
    "inf": 1.0,
    "art": 2.0,
    "arm": 3.2,
    "ftr": 3.2,
    "bmr": 4.2,
    "SS": 3.0,
    "CR": 4.2,
    "BB": 7.5,
    "CV": 7.5,
}
REPAIR_COST = 0.45
CASUALTY_POINT_WEIGHT = 0.08
RES_VALUE: dict[str, float] = {"oil": 1.25, "iron": 0.90, "osr": 0.65}
INFRA_BOMB_VALUE = 1.10

AIR_TROOPS = ("ftr", "bmr")
LAND_TROOPS = ("inf", "art", "arm")
SEA_TROOPS = ("BB", "CV", "CR", "SS")

COLOR_P_NUM: dict[str, int] = {
    c: DICE_FACES.count(c) for c in COLORS
}  # yellow=4, blue=3, green=2, red=1, white=1, black=1 (out of 12)
DENOM = len(DICE_FACES)  # 12

# Mapping from colored face -> eligible troops in a stage
_COLOR_TARGETS_AIR: dict[str, tuple[str, ...]] = {
    "green": ("ftr",),
    "red": ("bmr",),
}
_COLOR_TARGETS_LAND: dict[str, tuple[str, ...]] = {
    "yellow": ("inf",),
    "blue": ("art",),
    "green": ("arm",),
}
_COLOR_TARGETS_SEA: dict[str, tuple[str, ...]] = {
    "yellow": ("SS",),
    "blue": ("CR",),
    "green": ("CV",),
    "red": ("BB",),
}

_OFFENSIVE_STANCES = frozenset(("进攻", "空地支援", "战略轰炸", "对地", "对海", "对海轰炸"))


# ---------------------------------------------------------------------------
# Precomputed binomial PMF & exact slot damage helpers
# ---------------------------------------------------------------------------

def _build_binom_table() -> dict[tuple[int, int], tuple[float, ...]]:
    table: dict[tuple[int, int], tuple[float, ...]] = {}
    for n in range(MAX_DICE_PER_STAGE + 1):
        for p_num in (1, 2, 3, 4):
            p = p_num / DENOM
            q = 1.0 - p
            table[(n, p_num)] = tuple(
                comb(n, k) * (p ** k) * (q ** (n - k)) for k in range(n + 1)
            )
    return table


_BINOM_PMF = _build_binom_table()


def _binom_pmf_float(n: float, p_num: int) -> tuple[float, ...]:
    """Interpolated binomial PMF for non-negative continuous dice count `n`."""
    n = max(0.0, min(float(MAX_DICE_PER_STAGE), float(n)))
    n0 = int(n)
    frac = n - n0
    pmf0 = _BINOM_PMF[(n0, p_num)]
    if frac <= 1e-9 or n0 >= MAX_DICE_PER_STAGE:
        return pmf0
    pmf1 = _BINOM_PMF[(n0 + 1, p_num)]
    out = [pmf0[k] * (1.0 - frac) for k in range(n0 + 1)]
    out.append(0.0)
    for k in range(n0 + 2):
        out[k] += pmf1[k] * frac
    return tuple(out)


def _pmf_of_hits(n_dice: float, p_num: int, *, min_prob: float = 1e-6) -> list[tuple[int, float]]:
    """Return sparse `(hits, prob)` pairs above `min_prob` (renormalized)."""
    pmf = _binom_pmf_float(n_dice, p_num)
    out = [(k, pr) for k, pr in enumerate(pmf) if pr >= min_prob]
    if not out:
        return [(0, 1.0)]
    if min_prob > 1e-5:
        s = sum(pr for _, pr in out)
        if s > 0.0 and abs(s - 1.0) > 1e-9:
            inv = 1.0 / s
            out = [(k, pr * inv) for k, pr in out]
    return out


@dataclass
class SlotState:
    """Continuous HP-bucket representation of one `(troop, stance)` slot."""
    troop: str
    stance: str
    max_hp: int
    hp: list[float]  # index 0 = hp 1, index 1 = hp 2, index 2 = hp 3 (len == max_hp)

    def alive(self) -> float:
        return sum(self.hp)

    def copy(self) -> "SlotState":
        return SlotState(self.troop, self.stance, self.max_hp, list(self.hp))


def _make_slots(stances: Mapping[str, Mapping[str, int]], is_sea: bool) -> list[SlotState]:
    slots: list[SlotState] = []
    for troop in sorted(stances):
        for stance, cnt in sorted(stances[troop].items()):
            c = float(cnt)
            if c <= 0.0:
                continue
            sd = _SLOT_STATS.get((is_sea, troop, stance))
            if sd is None:
                continue
            mhp = int(sd["hp"])
            hp = [0.0] * mhp
            hp[mhp - 1] = c
            slots.append(SlotState(troop, stance, mhp, hp))
    return slots


def _slots_value_order(slots: list[SlotState], white_ok_only: bool = False) -> list[SlotState]:
    """Focus-fire order: prefer low-HP / high-value / offensive targets."""
    def _key(s: SlotState):
        return (-UNIT_VALUE.get(s.troop, 1.0), 0 if s.stance in _OFFENSIVE_STANCES else 1, s.troop, s.stance)
    if white_ok_only:
        return sorted((s for s in slots if _is_white_eligible(s.troop, s.stance)), key=_key)
    return sorted(slots, key=_key)


def _is_white_eligible(troop: str, stance: str) -> bool:
    return troop != "SS" and not (troop == "inf" and stance == "进攻")


def _damage_slot_bucket(slot: SlotState, amount: float, hp_idx: int) -> float:
    """Apply continuous `amount` hits to tokens in `slot` at HP = hp_idx + 1.

    Returns hits actually consumed (<= amount). Damaged tokens drop to hp_idx - 1 (or die if hp_idx == 0).
    """
    if amount <= 0.0 or hp_idx < 0 or hp_idx >= slot.max_hp:
        return 0.0
    avail = slot.hp[hp_idx]
    if avail <= 1e-12:
        return 0.0
    used = min(avail, amount)
    slot.hp[hp_idx] -= used
    if hp_idx > 0:
        slot.hp[hp_idx - 1] += used
    return used


def _absorb_escort_hit(
    troop: str,
    hp_idx: int,
    dmg: float,
    cur_esc: list[list[float]],
    escort_slots: list[SlotState] | None,
    *,
    allow_escort: bool,
) -> float:
    """Absorb lethal/severe (`hp <= 2`, i.e. `hp_idx <= 1`) hits on BB/CV via CR 护航."""
    if not allow_escort or not escort_slots or troop not in ("BB", "CV") or hp_idx > 1 or dmg <= 1e-12:
        return 0.0
    absorbed = 0.0
    for ei, es in enumerate(escort_slots):
        if absorbed >= dmg - 1e-12:
            break
        # Prefer full-HP CR (hp==2 -> hp_idx==1) before wounded CR (hp==1 -> hp_idx==0)
        for ehp in (1, 0):
            if ehp >= es.max_hp or absorbed >= dmg - 1e-12:
                continue
            can_abs = min(cur_esc[ei][ehp], dmg - absorbed)
            if can_abs > 1e-12:
                cur_esc[ei][ehp] -= can_abs
                if ehp > 0:
                    cur_esc[ei][ehp - 1] += can_abs
                absorbed += can_abs
    return absorbed


def _focus_fire_token(
    cur: list[list[float]],
    i: int,
    s: SlotState,
    rem: float,
    cur_esc: list[list[float]],
    escort_slots: list[SlotState] | None,
    *,
    allow_escort: bool,
    start_hp_idx: int,
) -> float:
    """Focus-fire tokens in slot `i` starting at `start_hp_idx`, finishing each token to 0 HP."""
    if start_hp_idx >= s.max_hp or rem <= 1e-12:
        return rem
    while cur[i][start_hp_idx] > 1e-12 and rem > 1e-12:
        u = min(1.0, cur[i][start_hp_idx])
        cur_idx = start_hp_idx
        while cur_idx >= 0 and rem > 1e-12:
            dmg = min(u, rem)
            esc_used = _absorb_escort_hit(
                s.troop, cur_idx, dmg, cur_esc, escort_slots, allow_escort=allow_escort
            )
            rem -= dmg
            direct = dmg - esc_used
            if direct > 1e-12:
                cur[i][cur_idx] -= direct
                if cur_idx > 0:
                    cur[i][cur_idx - 1] += direct
                u = direct
                cur_idx -= 1
            else:
                # Hit was absorbed by escort; retry same HP level if more hits remain
                if rem <= 1e-12:
                    break
        # Break out of outer loop if remaining tokens can't be touched (no progress guard)
        if rem <= 1e-12:
            break
    return rem


def _apply_colored_hits_exact(
    target_slots: list[SlotState],
    n_dice: float,
    p_num: int,
    *,
    is_sea: bool,
    color: str,
    allow_escort: bool = False,
    escort_slots: list[SlotState] | None = None,
    min_prob: float = 1e-6,
) -> float:
    """Apply exact expected damage of a single color batch against matching slots.

    Uses exact binomial distribution over total hits of `color` and simulates
    true War Room focus-firing (finish hp==1 first, then focus-fire one hp==2 or
    hp==3 token all the way to 0 HP before damaging the next token).
    Includes a closed-form O(|pmf|) fast path for uniform full-HP single slots.
    Returns expected leftover (unused) hits.
    """
    if n_dice <= 1e-9 or not target_slots:
        return 0.0
    pmf = _pmf_of_hits(n_dice, p_num, min_prob=min_prob)

    # Closed-form fast path: single slot, no escort, all tokens starting at full HP
    if len(target_slots) == 1 and not allow_escort:
        s0 = target_slots[0]
        mhp = s0.max_hp
        n_tok = s0.hp[mhp - 1]
        if n_tok > 0.0 and all(s0.hp[j] <= 1e-12 for j in range(mhp - 1)):
            n_int = round(n_tok)
            if abs(n_tok - n_int) < 1e-6 and n_int >= 1:
                new_hp = [0.0] * mhp
                wasted_exp = 0.0
                max_cap = n_int * mhp
                for h_total, prob in pmf:
                    if h_total >= max_cap:
                        wasted_exp += prob * (h_total - max_cap)
                        continue
                    kills = h_total // mhp
                    rem_h = h_total - kills * mhp
                    if rem_h > 0:
                        new_hp[mhp - rem_h - 1] += prob
                        new_hp[mhp - 1] += prob * (n_int - kills - 1)
                    else:
                        new_hp[mhp - 1] += prob * (n_int - kills)
                s0.hp = new_hp
                return wasted_exp

    ordered = sorted(
        target_slots,
        key=lambda s: (
            -UNIT_VALUE.get(s.troop, 1.0),
            0 if s.stance in _OFFENSIVE_STANCES else 1,
            s.troop,
            s.stance,
        ),
    )
    accum = [[0.0] * s.max_hp for s in ordered]
    esc_accum = [[0.0] * s.max_hp for s in (escort_slots or ())]
    wasted_exp = 0.0

    for h_total, prob in pmf:
        if h_total == 0:
            for i, s in enumerate(ordered):
                for j in range(s.max_hp):
                    accum[i][j] += prob * s.hp[j]
            if escort_slots:
                for i, s in enumerate(escort_slots):
                    for j in range(s.max_hp):
                        esc_accum[i][j] += prob * s.hp[j]
            continue

        cur = [list(s.hp) for s in ordered]
        cur_esc = [list(s.hp) for s in (escort_slots or ())]
        rem = float(h_total)

        # Pass 1: finish any existing hp==1 tokens first (instant permanent kill).
        # Pass 2: focus-fire hp==2 tokens one by one (2 -> 1 -> 0).
        # Pass 3: focus-fire hp==3 tokens one by one (3 -> 2 -> 1 -> 0).
        for target_hp_idx in (0, 1, 2):
            if rem <= 1e-12:
                break
            for i, s in enumerate(ordered):
                if rem <= 1e-12:
                    break
                if target_hp_idx >= s.max_hp or cur[i][target_hp_idx] <= 1e-12:
                    continue
                rem = _focus_fire_token(
                    cur, i, s, rem, cur_esc, escort_slots,
                    allow_escort=allow_escort, start_hp_idx=target_hp_idx,
                )

        wasted_exp += prob * rem
        for i, s in enumerate(ordered):
            for j in range(s.max_hp):
                accum[i][j] += prob * cur[i][j]
        if escort_slots:
            for i, s in enumerate(escort_slots):
                for j in range(s.max_hp):
                    esc_accum[i][j] += prob * cur_esc[i][j]

    for i, s in enumerate(ordered):
        s.hp = accum[i]
    if escort_slots:
        for i, s in enumerate(escort_slots):
            s.hp = esc_accum[i]
    return wasted_exp


def _apply_black_and_white_expected(
    slots: list[SlotState],
    n_dice: float,
    *,
    is_sea: bool,
    stage: str,
    escort_slots: list[SlotState] | None = None,
    min_prob: float = 1e-6,
) -> tuple[float, float]:
    """Apply exact binomial `black` (D, 1/12) then `white` (D, 1/12) hits optimally.

    Propagates exact PMF expectation over `k_black` and `k_white` so multi-HP
    finish probabilities match real D12 rolls without Jensen's inequality bias.
    Returns (wasted_black, wasted_white).
    """
    if n_dice <= 1e-9 or not slots:
        return 0.0, 0.0

    allow_esc = (stage == "surface" and is_sea and bool(escort_slots))
    ranked = _slots_value_order(slots)
    white_mask = [_is_white_eligible(s.troop, s.stance) for s in ranked]
    max_hps = [s.max_hp for s in ranked]
    n_s = len(ranked)
    esc_list = escort_slots or []
    n_e = len(esc_list)
    black_pmf = _pmf_of_hits(n_dice, COLOR_P_NUM["black"], min_prob=min_prob)
    white_pmf = _pmf_of_hits(n_dice, COLOR_P_NUM["white"], min_prob=min_prob)
    exp_white_hits = n_dice * (COLOR_P_NUM["white"] / DENOM)

    # ---- Step A: exact binomial expectation over k_black ----
    accum_s = [[0.0] * max_hps[i] for i in range(n_s)]
    accum_e = [[0.0] * s.max_hp for s in esc_list]
    wasted_black = 0.0
    base_white_now = sum(ranked[i].hp[0] for i in range(n_s) if white_mask[i])

    for kb, pb in black_pmf:
        if kb == 0:
            for i in range(n_s):
                hp_i = ranked[i].hp
                ac_i = accum_s[i]
                for j in range(max_hps[i]):
                    ac_i[j] += pb * hp_i[j]
            for ei in range(n_e):
                hp_e = esc_list[ei].hp
                ac_e = accum_e[ei]
                for j in range(esc_list[ei].max_hp):
                    ac_e[j] += pb * hp_e[j]
            continue

        cur = [list(s.hp) for s in ranked]
        cur_esc = [list(es.hp) for es in esc_list] if n_e else []
        rem_b = float(kb)

        def _hit_one(i: int, hp_idx: int, dmg: float) -> float:
            if allow_esc:
                esc_u = _absorb_escort_hit(ranked[i].troop, hp_idx, dmg, cur_esc, esc_list, allow_escort=True)
                direct = dmg - esc_u
            else:
                direct = dmg
            if direct > 1e-12:
                cur[i][hp_idx] -= direct
                if hp_idx > 0:
                    cur[i][hp_idx - 1] += direct
            return dmg

        # 1. If waiting white hits exceed current white-eligible hp==1 tokens,
        #    use black to knock high-value white-eligible hp==2 tokens down to hp==1.
        white_now = base_white_now
        need_setup = exp_white_hits - white_now
        if need_setup > 1e-9:
            for i in range(n_s):
                if rem_b <= 1e-9 or need_setup <= 1e-9:
                    break
                if max_hps[i] < 2 or not white_mask[i]:
                    continue
                if cur[i][1] > 1e-12:
                    take = min(cur[i][1], rem_b, need_setup)
                    before = cur[i][0]
                    _hit_one(i, 1, take)
                    rem_b -= take
                    delta = cur[i][0] - before
                    need_setup -= delta
                    white_now += delta

        # 2. Kill non-white-eligible hp==1 tokens (SS, inf-进攻) highest value first.
        for i in range(n_s):
            if rem_b <= 1e-9:
                break
            if white_mask[i] or cur[i][0] <= 1e-12:
                continue
            take = min(cur[i][0], rem_b)
            _hit_one(i, 0, take)
            rem_b -= take

        # 3. Kill surplus white-eligible hp==1 tokens above expected white hits.
        surplus = white_now - exp_white_hits
        if surplus > 1e-9 and rem_b > 1e-9:
            for i in range(n_s):
                if rem_b <= 1e-9 or surplus <= 1e-9:
                    break
                if not white_mask[i] or cur[i][0] <= 1e-12:
                    continue
                take = min(cur[i][0], rem_b, surplus)
                _hit_one(i, 0, take)
                rem_b -= take
                surplus -= take

        # 4. Focus-fire hp==2 tokens (if kb >= 2 can finish them!).
        for i in range(n_s):
            if rem_b <= 1e-9:
                break
            if max_hps[i] < 2 or cur[i][1] <= 1e-12:
                continue
            rem_b = _focus_fire_token(
                cur, i, ranked[i], rem_b, cur_esc, esc_list, allow_escort=allow_esc, start_hp_idx=1
            )

        # 5. Focus-fire hp==3 tokens.
        for i in range(n_s):
            if rem_b <= 1e-9:
                break
            if max_hps[i] < 3 or cur[i][2] <= 1e-12:
                continue
            rem_b = _focus_fire_token(
                cur, i, ranked[i], rem_b, cur_esc, esc_list, allow_escort=allow_esc, start_hp_idx=2
            )

        # 6. Spend any leftover black on remaining hp==1 tokens.
        for i in range(n_s):
            if rem_b <= 1e-9:
                break
            if cur[i][0] > 1e-12:
                take = min(cur[i][0], rem_b)
                _hit_one(i, 0, take)
                rem_b -= take

        wasted_black += pb * rem_b
        for i in range(n_s):
            ac_i = accum_s[i]
            cu_i = cur[i]
            for j in range(max_hps[i]):
                ac_i[j] += pb * cu_i[j]
        for ei in range(n_e):
            ac_e = accum_e[ei]
            cu_e = cur_esc[ei]
            for j in range(esc_list[ei].max_hp):
                ac_e[j] += pb * cu_e[j]

    for i in range(n_s):
        ranked[i].hp = accum_s[i]
    for ei in range(n_e):
        esc_list[ei].hp = accum_e[ei]

    # ---- Step B: exact binomial expectation over k_white ----
    white_ranked = _slots_value_order(slots, white_ok_only=True)
    if not white_ranked:
        return wasted_black, exp_white_hits

    nw = len(white_ranked)
    accum_w = [[0.0] * s.max_hp for s in white_ranked]
    accum_ew = [[0.0] * s.max_hp for s in esc_list]
    wasted_white = 0.0

    for kw, pw in white_pmf:
        if kw == 0:
            for i, s in enumerate(white_ranked):
                for j in range(s.max_hp):
                    accum_w[i][j] += pw * s.hp[j]
            for ei, es in enumerate(esc_list):
                for j in range(es.max_hp):
                    accum_ew[ei][j] += pw * es.hp[j]
            continue

        cur_w = [list(s.hp) for s in white_ranked]
        cur_ew = [list(es.hp) for es in esc_list]
        rem_w = float(kw)
        for i, s in enumerate(white_ranked):
            if rem_w <= 1e-9:
                break
            while cur_w[i][0] > 1e-12 and rem_w > 1e-9:
                take = min(cur_w[i][0], rem_w)
                esc_u = _absorb_escort_hit(s.troop, 0, take, cur_ew, esc_list, allow_escort=allow_esc)
                rem_w -= take
                direct = take - esc_u
                if direct > 1e-12:
                    cur_w[i][0] -= direct
                elif rem_w <= 1e-9:
                    break
        wasted_white += pw * rem_w
        for i in range(nw):
            for j in range(white_ranked[i].max_hp):
                accum_w[i][j] += pw * cur_w[i][j]
        for ei in range(n_e):
            for j in range(esc_list[ei].max_hp):
                accum_ew[ei][j] += pw * cur_ew[ei][j]

    for i in range(nw):
        white_ranked[i].hp = accum_w[i]
    for ei in range(n_e):
        esc_list[ei].hp = accum_ew[ei]

    return wasted_black, wasted_white


# ---------------------------------------------------------------------------
# Stage computations & full expected combat evaluator
# ---------------------------------------------------------------------------

def _stage_dice(slots: list[SlotState], stage: str, is_sea: bool, port_support: bool = False) -> float:
    total = 0.0
    for s in slots:
        alive = s.alive()
        if alive <= 1e-12:
            continue
        sd = _SLOT_STATS.get((is_sea, s.troop, s.stance), {})
        if stage == "air":
            total += alive * float(sd.get("air", 0))
        elif stage == "bombing":
            if sd.get("surface_label") == "轰炸":
                total += alive * float(sd.get("surface", 0))
        elif stage == "surface":
            if sd.get("surface_label") != "轰炸":
                total += alive * float(sd.get("surface", 0))
    if stage == "surface" and is_sea and port_support:
        has_navy = any(s.troop in SEA_TROOPS and s.alive() > 1e-6 for s in slots)
        if has_navy:
            total += 2.0
    return total if stage == "bombing" else min(float(MAX_DICE_PER_STAGE), total)


def _smooth_force_advantage_prob(
    slots_a: list[SlotState], slots_b: list[SlotState], is_sea: bool
) -> tuple[float, float]:
    """Return `(p_adv_a, p_adv_b)` using smooth presence probabilities for fractional survival."""
    adv_troops = SEA_TROOPS if is_sea else LAND_TROOPS
    # Exact DP over distinct troop count distribution (at most 3 or 4 troops -> <= 16 states!)
    def _dist(slots: list[SlotState]) -> list[float]:
        probs = [1.0]
        for tr in adv_troops:
            cnt = sum(s.alive() for s in slots if s.troop == tr)
            p_present = max(0.0, min(1.0, cnt))
            nxt = [0.0] * (len(probs) + 1)
            for k, pk in enumerate(probs):
                nxt[k] += pk * (1.0 - p_present)
                nxt[k + 1] += pk * p_present
            probs = nxt
        return probs

    da = _dist(slots_a)
    db = _dist(slots_b)
    p_a = 0.0
    p_b = 0.0
    for ka, pa in enumerate(da):
        for kb, pb in enumerate(db):
            if ka > kb:
                p_a += pa * pb
            elif kb > ka:
                p_b += pa * pb
    return p_a, p_b


def _expected_garrison_loss(ground_slots: list[SlotState]) -> tuple[float, dict[str, float]]:
    """Exact analytical expectation of the 2-dice empty-province garrison roll."""
    present = {tr: sum(s.alive() for s in ground_slots if s.troop == tr) for tr in LAND_TROOPS}
    if sum(present.values()) <= 1e-9:
        return 0.0, {}
    # Enumerate all 12x12 = 144 dice pairs exactly!
    losses: dict[str, float] = {tr: 0.0 for tr in LAND_TROOPS}
    total_loss = 0.0
    color_order = (("yellow", "inf"), ("blue", "art"), ("green", "arm"))
    inv = 1.0 / (DENOM * DENOM)
    for f1 in DICE_FACES:
        for f2 in DICE_FACES:
            counts = Counter((f1, f2))
            blacks = counts["black"]
            hit_tr = ""
            for col, tr in color_order:
                if present[tr] > 1e-9 and counts[col] + blacks >= 2:
                    hit_tr = tr
                    break
            if not hit_tr and blacks >= 2:
                for tr in LAND_TROOPS:
                    if present[tr] > 1e-9:
                        hit_tr = tr
                        break
            if hit_tr:
                losses[hit_tr] += inv
                total_loss += inv
    # Deduct expected loss from matching slots (preferring offensive/lowest value matching combat_session)
    for tr, dmg in losses.items():
        if dmg <= 1e-12:
            continue
        rem = dmg
        for s in ground_slots:
            if s.troop != tr or rem <= 1e-12:
                continue
            alive = s.alive()
            if alive <= 1e-12:
                continue
            take = min(alive, rem)
            ratio = (alive - take) / alive
            s.hp = [x * ratio for x in s.hp]
            rem -= take
    return total_loss, {k: v for k, v in losses.items() if v > 1e-12}


def _expected_bombing_outcome(
    bomber_dice: float,
    pending_builds: Mapping[str, int],
    tile_res_cap: Mapping[str, int],
    enemy_stockpile: Mapping[str, int],
    *,
    is_sea: bool,
    capture_prob: float,
    can_produce_units: bool,
    bomb_tokens: int,
) -> tuple[dict[str, float], dict[str, float], float, float]:
    """Exact expected strategic bombing damage.

    Assumes smart target selection: destroy builds unless we expect to capture them
    (when capture_prob > 0.6 we prefer resources/infra instead of burning our own spoils).
    Returns (exp_build_losses, exp_res_losses, exp_infra_hits, raw_value_gain).
    """
    if bomber_dice <= 1e-9:
        return {}, {}, 0.0, 0.0

    # Expected hits by face
    p_face = {c: COLOR_P_NUM[c] / DENOM for c in COLORS}
    build_rem = {k: float(v) for k, v in pending_builds.items() if v > 0}
    res_rem = {
        k: float(min(tile_res_cap.get(k, 0), enemy_stockpile.get(k, 0)))
        for k in ("oil", "iron", "osr")
        if tile_res_cap.get(k, 0) > 0 and enemy_stockpile.get(k, 0) > 0
    }
    build_losses: dict[str, float] = {}
    res_losses: dict[str, float] = {}
    infra_hits = 0.0
    burn_builds = capture_prob < 0.65

    black_rem = bomber_dice * p_face["black"]

    for face, troops in _BOMB_TROOPS.items():
        hits = bomber_dice * p_face[face]
        if burn_builds:
            for tr in sorted(troops, key=lambda t: -UNIT_VALUE.get(t, 1.0)):
                avail = build_rem.get(tr, 0.0)
                used = min(hits, avail)
                if used > 1e-12:
                    build_rem[tr] -= used
                    build_losses[tr] = build_losses.get(tr, 0.0) + used
                    hits -= used
        # Remaining colored die hits tile resource if available
        res_key = _BOMB_RESOURCES.get(face)
        if res_key and hits > 1e-12 and res_rem.get(res_key, 0.0) > 1e-12:
            used = min(hits, res_rem[res_key])
            res_rem[res_key] -= used
            res_losses[res_key] = res_losses.get(res_key, 0.0) + used
            hits -= used

    # Allocate black wildcard: builds (if not capturing) > high-value resources > infra
    if burn_builds and black_rem > 1e-12:
        for tr in sorted(build_rem, key=lambda t: -UNIT_VALUE.get(t, 1.0)):
            if black_rem <= 1e-12:
                break
            used = min(black_rem, build_rem[tr])
            if used > 1e-12:
                build_rem[tr] -= used
                build_losses[tr] = build_losses.get(tr, 0.0) + used
                black_rem -= used
    for rk in ("oil", "iron", "osr"):
        if black_rem <= 1e-12:
            break
        used = min(black_rem, res_rem.get(rk, 0.0))
        if used > 1e-12:
            res_rem[rk] -= used
            res_losses[rk] = res_losses.get(rk, 0.0) + used
            black_rem -= used
    if not is_sea and black_rem > 1e-12:
        cap_infra = max(0.0, (4.0 - bomb_tokens) if can_produce_units else (1.0 - bomb_tokens))
        infra_hits += min(black_rem, cap_infra)
    if not is_sea:
        white_hits = bomber_dice * p_face["white"]
        cap_infra = max(0.0, (4.0 - bomb_tokens) if can_produce_units else (1.0 - bomb_tokens))
        infra_hits = min(cap_infra, infra_hits + white_hits)

    # Value of bombing: destroying a build or factory you are about to capture hurts you!
    build_val = sum(UNIT_VALUE.get(k, 1.0) * v for k, v in build_losses.items())
    res_val = sum(RES_VALUE.get(k, 0.8) * v for k, v in res_losses.items()) * (1.0 - 1.2 * capture_prob)
    infra_val = infra_hits * (INFRA_BOMB_VALUE if can_produce_units else 0.45) * (1.0 - 2.0 * capture_prob)
    net_val = (1.0 - 2.0 * capture_prob) * build_val + res_val + infra_val
    return build_losses, res_losses, infra_hits, net_val


def _finalize_slots_post_combat(
    slots: list[SlotState],
    *,
    is_sea: bool,
    port_support: bool,
    repair_budget: float,
    initial_counts: Mapping[str, float] | None = None,
) -> tuple[dict[str, float], dict[str, float], float, dict[str, float]]:
    """Compute expected surviving troops, casualties, repair cost, and escaped subs.

    Applies exact War Room post-combat rules:
      - hp==2 on max_hp==3 auto-heals for free.
      - SS at hp==1 crash-dives (survives, tracked in `escaped`).
      - hp==1 on max_hp>=2 (non-SS) repairs if port support (free) or budget remains & worth it.
    """
    survivors: dict[str, float] = {}
    casualties: dict[str, float] = {}
    escaped: dict[str, float] = {}
    rem_budget = float(repair_budget)
    repair_spend = 0.0

    # Repair highest-value damaged units first
    for s in sorted(slots, key=lambda x: -UNIT_VALUE.get(x.troop, 1.0)):
        surv = 0.0
        # Full HP and hp==2/max_hp==3 always survive free
        if s.max_hp == 3:
            surv += s.hp[2] + s.hp[1]
            damaged_1 = s.hp[0]
        elif s.max_hp == 2:
            surv += s.hp[1]
            damaged_1 = s.hp[0]
        else:
            surv += s.hp[0]
            damaged_1 = 0.0

        if damaged_1 > 1e-12:
            if s.troop == "SS":
                surv += damaged_1
                escaped[s.troop] = escaped.get(s.troop, 0.0) + damaged_1
            elif is_sea and port_support and s.troop in SEA_TROOPS:
                surv += damaged_1
            elif UNIT_VALUE.get(s.troop, 1.0) > REPAIR_COST and rem_budget > 1e-12:
                repaired = min(damaged_1, rem_budget)
                surv += repaired
                rem_budget -= repaired
                repair_spend += repaired * REPAIR_COST
                lost = damaged_1 - repaired
                if lost > 1e-12:
                    casualties[s.troop] = casualties.get(s.troop, 0.0) + lost
            else:
                casualties[s.troop] = casualties.get(s.troop, 0.0) + damaged_1

        if surv > 1e-12:
            survivors[s.troop] = survivors.get(s.troop, 0.0) + surv

    # Add outright kills (hp == 0 during combat) by comparing initial counts vs surviving + unrepaired
    if initial_counts is not None:
        for tr, init_n in initial_counts.items():
            dead = float(init_n) - survivors.get(tr, 0.0) - casualties.get(tr, 0.0)
            if dead > 1e-9:
                casualties[tr] = casualties.get(tr, 0.0) + dead

    return survivors, casualties, repair_spend, escaped


@dataclass(frozen=True)
class CombatExpectedResult:
    """Zero-variance analytical outcome of a single battle."""
    payoff_axis: float
    axis_survivors: dict[str, float]
    allies_survivors: dict[str, float]
    axis_casualties: dict[str, float]
    allies_casualties: dict[str, float]
    p_capture_axis: float
    p_capture_allies: float
    bomb_losses: dict[str, dict[str, float]] = field(default_factory=dict)
    res_losses: dict[str, dict[str, float]] = field(default_factory=dict)
    infra_hits: dict[str, float] = field(default_factory=dict)
    axis_repair_cost: float = 0.0
    allies_repair_cost: float = 0.0
    axis_adv_prob: float = 0.0
    allies_adv_prob: float = 0.0
    # Per-slot expected surviving counts `(troop, stance) -> float` for apply_expected_combat
    axis_slot_survivors: dict[tuple[str, str], list[float]] = field(default_factory=dict)
    allies_slot_survivors: dict[tuple[str, str], list[float]] = field(default_factory=dict)


def _capture_probabilities(
    ax_surv_ground: float,
    al_surv_ground: float,
    tile_owner_side: str | None,
    is_sea: bool,
) -> tuple[float, float]:
    """Smooth capture probability from expected surviving ground counts."""
    if is_sea:
        return 0.0, 0.0
    if ax_surv_ground <= 1e-6 and al_surv_ground <= 1e-6:
        return 0.0, 0.0
    if ax_surv_ground > 1e-6 and al_surv_ground <= 1e-6:
        return (1.0 if tile_owner_side != "axis" else 0.0), 0.0
    if al_surv_ground > 1e-6 and ax_surv_ground <= 1e-6:
        return 0.0, (1.0 if tile_owner_side != "allies" else 0.0)
    # Both sides have expected surviving ground units: smooth logistic CDF over margin.
    # Calibrated against typical land battle variance (~1.2 units std dev).
    diff = ax_surv_ground - al_surv_ground
    p_ax_win = 1.0 / (1.0 + exp(-max(-20.0, min(20.0, diff / 0.85))))
    p_al_win = 1.0 - p_ax_win
    return (
        p_ax_win if tile_owner_side != "axis" else 0.0,
        p_al_win if tile_owner_side != "allies" else 0.0,
    )


def expected_combat_outcome(
    axis_stances: Mapping[str, Mapping[str, int]],
    allies_stances: Mapping[str, Mapping[str, int]],
    *,
    is_sea: bool = False,
    tile_owner_side: str | None = None,
    tile_vp: int = 0,
    is_capital: bool = False,
    factory_limit: int = 0,
    bomb_tokens: int = 0,
    tile_res_cap: Mapping[str, int] | None = None,
    enemy_stockpile: Mapping[str, Mapping[str, int]] | None = None,
    pending_builds: Mapping[str, Mapping[str, int]] | None = None,
    port_support: Mapping[str, bool] | None = None,
    repair_budget: Mapping[str, float] | None = None,
    fast: bool = False,
) -> CombatExpectedResult:
    """Compute exact zero-variance multi-stage expected outcome for a battle."""
    min_prob = 5e-4 if fast else 1e-6
    ax_init_counts = Counter()
    for tr, m in axis_stances.items():
        ax_init_counts[tr] += sum(m.values())
    al_init_counts = Counter()
    for tr, m in allies_stances.items():
        al_init_counts[tr] += sum(m.values())

    ax_slots = _make_slots(axis_stances, is_sea)
    al_slots = _make_slots(allies_stances, is_sea)
    port_sup = port_support or {}
    rep_bud = repair_budget or {"axis": 100.0, "allies": 100.0}
    builds = pending_builds or {}
    stocks = enemy_stockpile or {}
    res_cap = tile_res_cap or {}

    has_ax = bool(ax_slots)
    has_al = bool(al_slots)

    # Check why bomber chose 战略轰炸: in empty enemy factory, note tile_owner_side == "axis" (GER) and inv_side == "allies" (SOV)
    # Also ensure we check the same sign for empty province bombing when builds are present.
    if not is_sea and (has_ax != has_al):
        inv_side = "axis" if has_ax else "allies"
        inv_slots = ax_slots if has_ax else al_slots
        ground = [s for s in inv_slots if s.troop in LAND_TROOPS]
        g_loss_total, g_loss_map = _expected_garrison_loss(ground)
        b_dice = _stage_dice(inv_slots, "bombing", False)
        def_side = "allies" if inv_side == "axis" else "axis"
        b_losses: dict[str, dict[str, float]] = {}
        r_losses: dict[str, dict[str, float]] = {}
        i_hits: dict[str, float] = {}
        bomb_val = 0.0
        inv_ground_surv = sum(s.alive() for s in ground)
        p_cap_inv = 1.0 if (inv_ground_surv > 1e-6 and tile_owner_side != inv_side) else 0.0
        if b_dice > 1e-9 and def_side == tile_owner_side:
            bl, rl, ih, bomb_val = _expected_bombing_outcome(
                b_dice,
                builds.get(def_side, {}),
                res_cap,
                stocks.get(def_side, {}),
                is_sea=False,
                capture_prob=p_cap_inv,
                can_produce_units=factory_limit > 0,
                bomb_tokens=bomb_tokens,
            )
            if bl:
                b_losses[def_side] = bl
            if rl:
                r_losses[def_side] = rl
            if ih:
                i_hits[def_side] = ih
        surv, cas, rep, _ = _finalize_slots_post_combat(
            inv_slots, is_sea=False, port_support=False, repair_budget=rep_bud.get(inv_side, 100.0),
            initial_counts=ax_init_counts if inv_side == "axis" else al_init_counts,
        )
        # Garrison instantly destroys tokens (not repairable)
        loss_val = sum(
            (UNIT_VALUE.get(tr, 1.0) + CASUALTY_POINT_WEIGHT * CASUALTY_POINTS.get(tr, 0)) * n
            for tr, n in g_loss_map.items()
        )
        tile_val = (
            (22.0 if is_capital else 0.0)
            + 2.2 * tile_vp
            + 1.2 * factory_limit
            + 2.0 * sum(UNIT_VALUE.get(k, 1.0) * v for k, v in builds.get(def_side, {}).items())
        )
        inv_payoff = p_cap_inv * tile_val + bomb_val - loss_val
        p_cap_ax = p_cap_inv if inv_side == "axis" else 0.0
        p_cap_al = p_cap_inv if inv_side == "allies" else 0.0
        return CombatExpectedResult(
            payoff_axis=inv_payoff if inv_side == "axis" else -inv_payoff,
            axis_survivors=surv if inv_side == "axis" else {},
            allies_survivors=surv if inv_side == "allies" else {},
            axis_casualties=cas if inv_side == "axis" else {},
            allies_casualties=cas if inv_side == "allies" else {},
            p_capture_axis=p_cap_ax,
            p_capture_allies=p_cap_al,
            bomb_losses=b_losses,
            res_losses=r_losses,
            infra_hits=i_hits,
            axis_slot_survivors={(s.troop, s.stance): list(s.hp) for s in ax_slots},
            allies_slot_survivors={(s.troop, s.stance): list(s.hp) for s in al_slots},
        )

    # ---------------- Stage 1: Air combat ----------------
    ax_air = [s for s in ax_slots if s.troop in AIR_TROOPS]
    al_air = [s for s in al_slots if s.troop in AIR_TROOPS]
    if ax_air or al_air:
        ax_air_dice = _stage_dice(ax_slots, "air", is_sea)
        al_air_dice = _stage_dice(al_slots, "air", is_sea)
        if ax_air_dice > 1e-9 and al_air:
            for col, trs in _COLOR_TARGETS_AIR.items():
                targets = [s for s in al_air if s.troop in trs]
                if targets:
                    _apply_colored_hits_exact(targets, ax_air_dice, COLOR_P_NUM[col], is_sea=is_sea, color=col, min_prob=min_prob)
            _apply_black_and_white_expected(al_air, ax_air_dice, is_sea=is_sea, stage="air", min_prob=min_prob)
        if al_air_dice > 1e-9 and ax_air:
            for col, trs in _COLOR_TARGETS_AIR.items():
                targets = [s for s in ax_air if s.troop in trs]
                if targets:
                    _apply_colored_hits_exact(targets, al_air_dice, COLOR_P_NUM[col], is_sea=is_sea, color=col, min_prob=min_prob)
            _apply_black_and_white_expected(ax_air, al_air_dice, is_sea=is_sea, stage="air", min_prob=min_prob)

    # ---------------- Stage 3 preview (surface) ----------------
    # Compute surface combat using surviving air & full surface units.
    ax_surf = [s for s in ax_slots if s.troop not in AIR_TROOPS]
    al_surf = [s for s in al_slots if s.troop not in AIR_TROOPS]
    ax_surf_dice = _stage_dice(ax_slots, "surface", is_sea, port_support=bool(port_sup.get("axis")))
    al_surf_dice = _stage_dice(al_slots, "surface", is_sea, port_support=bool(port_sup.get("allies")))
    p_adv_ax, p_adv_al = _smooth_force_advantage_prob(ax_surf, al_surf, is_sea)

    color_map = _COLOR_TARGETS_SEA if is_sea else _COLOR_TARGETS_LAND
    ax_esc = [s for s in ax_surf if s.troop == "CR" and s.stance == "护航"] if is_sea else None
    al_esc = [s for s in al_surf if s.troop == "CR" and s.stance == "护航"] if is_sea else None

    if ax_surf_dice > 1e-9 and al_surf:
        for col, trs in color_map.items():
            targets = [s for s in al_surf if s.troop in trs]
            if targets:
                allow_e = is_sea and col in ("green", "red") and bool(al_esc)
                _apply_colored_hits_exact(
                    targets, ax_surf_dice, COLOR_P_NUM[col],
                    is_sea=is_sea, color=col, allow_escort=allow_e, escort_slots=al_esc if allow_e else None,
                    min_prob=min_prob,
                )
        # Black/white dice are cancelled when defender holds surface_advantage
        eff_ax_bw_dice = ax_surf_dice * (1.0 - p_adv_al)
        _apply_black_and_white_expected(
            al_surf, eff_ax_bw_dice, is_sea=is_sea, stage="surface", escort_slots=al_esc, min_prob=min_prob
        )

    if al_surf_dice > 1e-9 and ax_surf:
        for col, trs in color_map.items():
            targets = [s for s in ax_surf if s.troop in trs]
            if targets:
                allow_e = is_sea and col in ("green", "red") and bool(ax_esc)
                _apply_colored_hits_exact(
                    targets, al_surf_dice, COLOR_P_NUM[col],
                    is_sea=is_sea, color=col, allow_escort=allow_e, escort_slots=ax_esc if allow_e else None,
                    min_prob=min_prob,
                )
        eff_al_bw_dice = al_surf_dice * (1.0 - p_adv_ax)
        _apply_black_and_white_expected(
            ax_surf, eff_al_bw_dice, is_sea=is_sea, stage="surface", escort_slots=ax_esc, min_prob=min_prob
        )

    ax_surv, ax_cas, ax_rep, _ = _finalize_slots_post_combat(
        ax_slots, is_sea=is_sea, port_support=bool(port_sup.get("axis")), repair_budget=rep_bud.get("axis", 100.0),
        initial_counts=ax_init_counts,
    )
    al_surv, al_cas, al_rep, _ = _finalize_slots_post_combat(
        al_slots, is_sea=is_sea, port_support=bool(port_sup.get("allies")), repair_budget=rep_bud.get("allies", 100.0),
        initial_counts=al_init_counts,
    )

    # Capture probabilities (ground only)
    ax_ground_surv = sum(ax_surv.get(k, 0.0) for k in LAND_TROOPS)
    al_ground_surv = sum(al_surv.get(k, 0.0) for k in LAND_TROOPS)
    p_cap_ax, p_cap_al = _capture_probabilities(ax_ground_surv, al_ground_surv, tile_owner_side, is_sea)

    # ---------------- Stage 2: Strategic bombing (valued with final capture odds) ----------------
    bomb_losses: dict[str, dict[str, float]] = {}
    res_losses: dict[str, dict[str, float]] = {}
    infra_hits: dict[str, float] = {}
    bomb_val_ax = 0.0
    if not is_sea:
        ax_b_dice = _stage_dice(ax_slots, "bombing", False)
        al_b_dice = _stage_dice(al_slots, "bombing", False)
        if ax_b_dice > 1e-9 and tile_owner_side == "allies":
            bl, rl, ih, val = _expected_bombing_outcome(
                ax_b_dice, builds.get("allies", {}), res_cap, stocks.get("allies", {}),
                is_sea=False, capture_prob=p_cap_ax, can_produce_units=factory_limit > 0, bomb_tokens=bomb_tokens,
            )
            if bl:
                bomb_losses["allies"] = bl
            if rl:
                res_losses["allies"] = rl
            if ih:
                infra_hits["allies"] = ih
            bomb_val_ax += val
        if al_b_dice > 1e-9 and tile_owner_side == "axis":
            bl, rl, ih, val = _expected_bombing_outcome(
                al_b_dice, builds.get("axis", {}), res_cap, stocks.get("axis", {}),
                is_sea=False, capture_prob=p_cap_al, can_produce_units=factory_limit > 0, bomb_tokens=bomb_tokens,
            )
            if bl:
                bomb_losses["axis"] = bl
            if rl:
                res_losses["axis"] = rl
            if ih:
                infra_hits["axis"] = ih
            bomb_val_ax -= val

    # Compute zero-sum payoff (Axis perspective)
    def _loss_score(cas: dict[str, float], rep_cost: float) -> float:
        return rep_cost + sum(
            (UNIT_VALUE.get(tr, 1.0) + CASUALTY_POINT_WEIGHT * CASUALTY_POINTS.get(tr, 0)) * n
            for tr, n in cas.items()
        )

    ax_loss = _loss_score(ax_cas, ax_rep)
    al_loss = _loss_score(al_cas, al_rep)

    def _tile_swing_val(captured_side: str) -> float:
        def_side = "allies" if captured_side == "axis" else "axis"
        build_v = sum(UNIT_VALUE.get(k, 1.0) * v for k, v in builds.get(def_side, {}).items())
        return (22.0 if is_capital else 0.0) + 2.2 * tile_vp + 1.2 * factory_limit + 2.0 * build_v

    cap_val_ax = p_cap_ax * _tile_swing_val("axis") - p_cap_al * _tile_swing_val("allies")
    payoff_ax = (al_loss - ax_loss) + cap_val_ax + bomb_val_ax

    return CombatExpectedResult(
        payoff_axis=payoff_ax,
        axis_survivors=ax_surv,
        allies_survivors=al_surv,
        axis_casualties=ax_cas,
        allies_casualties=al_cas,
        p_capture_axis=p_cap_ax,
        p_capture_allies=p_cap_al,
        bomb_losses=bomb_losses,
        res_losses=res_losses,
        infra_hits=infra_hits,
        axis_repair_cost=ax_rep,
        allies_repair_cost=al_rep,
        axis_adv_prob=p_adv_ax,
        allies_adv_prob=p_adv_al,
        axis_slot_survivors={(s.troop, s.stance): list(s.hp) for s in ax_slots},
        allies_slot_survivors={(s.troop, s.stance): list(s.hp) for s in al_slots},
    )


# ---------------------------------------------------------------------------
# Stance candidate generation & zero-sum game solver
# ---------------------------------------------------------------------------

def generate_stance_candidates(
    counts: Mapping[str, int],
    allowed: Mapping[str, list[str]],
    is_sea: bool,
    *,
    enemy_has_air: bool = True,
    has_enemy_builds: bool = False,
    max_candidates: int = 24,
    include_splits: bool = True,
) -> list[dict[str, dict[str, int]]]:
    """Generate pure stance combinations plus key tactical splits, pruned cleanly."""
    clean_counts = {k: int(v) for k, v in counts.items() if int(v) > 0 and k in allowed}
    if not clean_counts:
        return [{}]

    # Filter obviously dominated options (e.g., AA/air-superiority against 0 enemy air)
    eff_allowed: dict[str, list[str]] = {}
    for tr, opts in allowed.items():
        if tr not in clean_counts:
            continue
        if len(opts) <= 1:
            eff_allowed[tr] = list(opts)
            continue
        if not enemy_has_air:
            if tr == "ftr":
                eff_allowed[tr] = [o for o in opts if o != "制空"] or list(opts)
                continue
            if tr == "art":
                eff_allowed[tr] = [o for o in opts if o != "防空"] or list(opts)
                continue
            if tr in ("BB", "CV"):
                eff_allowed[tr] = [o for o in opts if o != "防空"] or list(opts)
                continue
        if not has_enemy_builds and tr == "bmr" and not is_sea:
            eff_allowed[tr] = [o for o in opts if o == "空地支援"] or list(opts)
            continue
        eff_allowed[tr] = list(opts)

    dual = [tr for tr in sorted(eff_allowed) if len(eff_allowed[tr]) > 1]
    seen: set[tuple] = set()
    out: list[dict[str, dict[str, int]]] = []

    def _add(mode: dict[str, dict[str, int]]) -> None:
        key = tuple(
            (tr, tuple(sorted((st, int(n)) for st, n in m.items() if n > 0)))
            for tr, m in sorted(mode.items())
        )
        if key not in seen:
            seen.add(key)
            out.append({tr: {st: int(n) for st, n in m.items() if n > 0} for tr, m in mode.items()})

    # 1. All pure stance combinations
    for combo in product(*(eff_allowed[tr] for tr in sorted(eff_allowed))):
        mode = {tr: {st: clean_counts[tr]} for tr, st in zip(sorted(eff_allowed), combo)}
        _add(mode)
        if len(out) >= max_candidates:
            return out

    # 2. High-value tactical splits on top of the first few pure modes
    if include_splits and dual and out:
        base_modes = list(out[:3])
        for tr in dual:
            cnt = clean_counts[tr]
            if cnt < 2:
                continue
            a, b = eff_allowed[tr][:2]
            splits = [(1, cnt - 1), (cnt - 1, 1)]
            if cnt >= 3:
                splits.append((cnt // 2, cnt - cnt // 2))
            for n1, n2 in splits:
                for base in base_modes:
                    if len(out) >= max_candidates:
                        return out
                    cand = dict(base)
                    cand[tr] = {a: n1, b: n2}
                    _add(cand)
    return out


def solve_zero_sum_game(
    payoff_matrix: np.ndarray, *, iters: int = 250
) -> tuple[np.ndarray, np.ndarray, float]:
    """Solve a zero-sum matrix game (row maximizes, col minimizes).

    Checks for exact pure saddle points first; otherwise runs Regret Matching+
    for `iters` iterations in pure NumPy. Returns `(row_probs, col_probs, value)`.
    """
    m = np.asarray(payoff_matrix, dtype=np.float64)
    n_r, n_c = m.shape
    if n_r == 1:
        j = int(np.argmin(m[0]))
        p_c = np.zeros(n_c, dtype=np.float64)
        p_c[j] = 1.0
        return np.array([1.0]), p_c, float(m[0, j])
    if n_c == 1:
        i = int(np.argmax(m[:, 0]))
        p_r = np.zeros(n_r, dtype=np.float64)
        p_r[i] = 1.0
        return p_r, np.array([1.0]), float(m[i, 0])

    # Pure saddle point check
    row_mins = m.min(axis=1)
    col_maxs = m.max(axis=0)
    maximin = float(row_mins.max())
    minimax = float(col_maxs.min())
    if minimax - maximin <= 1e-9:
        i = int(np.argmax(row_mins))
        j = int(np.argmin(col_maxs))
        p_r = np.zeros(n_r, dtype=np.float64)
        p_c = np.zeros(n_c, dtype=np.float64)
        p_r[i] = 1.0
        p_c[j] = 1.0
        return p_r, p_c, 0.5 * (maximin + minimax)

    # Regret Matching+ (fast convergence for small zero-sum games)
    reg_r = np.zeros(n_r, dtype=np.float64)
    reg_c = np.zeros(n_c, dtype=np.float64)
    sum_r = np.zeros(n_r, dtype=np.float64)
    sum_c = np.zeros(n_c, dtype=np.float64)
    for t in range(1, iters + 1):
        sr = reg_r.sum()
        p_r = reg_r / sr if sr > 1e-12 else np.full(n_r, 1.0 / n_r)
        sc = reg_c.sum()
        p_c = reg_c / sc if sc > 1e-12 else np.full(n_c, 1.0 / n_c)

        ev_r = m @ p_c
        u_r = float(p_r @ ev_r)
        reg_r = np.maximum(0.0, reg_r + (ev_r - u_r))

        ev_c = p_r @ m  # col minimizes
        u_c = float(ev_c @ p_c)
        reg_c = np.maximum(0.0, reg_c + (u_c - ev_c))

        w = float(t)  # linear averaging accelerates RM+
        sum_r += w * p_r
        sum_c += w * p_c

    p_r = sum_r / max(sum_r.sum(), 1e-12)
    p_c = sum_c / max(sum_c.sum(), 1e-12)
    val = float(p_r @ m @ p_c)
    return p_r, p_c, val


def _stance_key(stances: Mapping[str, Mapping[str, int]]) -> tuple:
    return tuple(
        (tr, tuple(sorted((st, int(n)) for st, n in m.items() if n > 0)))
        for tr, m in sorted(stances.items())
    )


_GLOBAL_BATTLE_CACHE: dict[tuple, tuple] = {}


def _solve_battle_sides(
    ax_counts: Mapping[str, int],
    al_counts: Mapping[str, int],
    *,
    is_sea: bool,
    tile_owner_side: str | None,
    tile_vp: int = 0,
    is_capital: bool = False,
    factory_limit: int = 0,
    bomb_tokens: int = 0,
    tile_res_cap: Mapping[str, int] | None = None,
    enemy_stockpile: Mapping[str, Mapping[str, int]] | None = None,
    pending_builds: Mapping[str, Mapping[str, int]] | None = None,
    port_support: Mapping[str, bool] | None = None,
    repair_budget: Mapping[str, float] | None = None,
    cache: dict | None = None,
    fast: bool = False,
) -> tuple[dict[str, dict[str, int]], dict[str, dict[str, int]], CombatExpectedResult, float]:
    """Solve optimal stances for both sides on a single conflict tile (cached)."""
    cache_key = (
        tuple(sorted((k, int(v)) for k, v in ax_counts.items() if v > 0)),
        tuple(sorted((k, int(v)) for k, v in al_counts.items() if v > 0)),
        bool(is_sea),
        tile_owner_side,
        int(tile_vp),
        bool(is_capital),
        int(factory_limit),
        int(bomb_tokens),
        tuple(sorted((k, int(v)) for k, v in (tile_res_cap or {}).items())),
        tuple(sorted((s, tuple(sorted((k, int(v)) for k, v in m.items() if v > 0))) for s, m in (pending_builds or {}).items())),
        bool((port_support or {}).get("axis")),
        bool((port_support or {}).get("allies")),
        bool(fast),
    )
    if cache is not None:
        hit = cache.get(cache_key)
        if hit is not None:
            return hit
    g_hit = _GLOBAL_BATTLE_CACHE.get(cache_key)
    if g_hit is not None:
        if cache is not None:
            cache[cache_key] = g_hit
        return g_hit

    slots_ref = OCEAN_SLOTS if is_sea else LAND_SLOTS
    def _allowed_for(counts):
        return {tr: [s["stance"] for s in slots_ref if s["troop"] == tr] for tr in counts if counts[tr] > 0}

    ax_has_air = any(ax_counts.get(t, 0) > 0 for t in AIR_TROOPS)
    al_has_air = any(al_counts.get(t, 0) > 0 for t in AIR_TROOPS)
    builds = pending_builds or {}
    max_cands = 6 if fast else 16
    inc_splits = not fast
    ax_cands = generate_stance_candidates(
        ax_counts, _allowed_for(ax_counts), is_sea,
        enemy_has_air=al_has_air,
        has_enemy_builds=(tile_owner_side == "allies" and bool(builds.get("allies"))),
        max_candidates=max_cands,
        include_splits=inc_splits,
    )
    al_cands = generate_stance_candidates(
        al_counts, _allowed_for(al_counts), is_sea,
        enemy_has_air=ax_has_air,
        has_enemy_builds=(tile_owner_side == "axis" and bool(builds.get("axis"))),
        max_candidates=max_cands,
        include_splits=inc_splits,
    )

    n_r, n_c = len(ax_cands), len(al_cands)
    mat = np.zeros((n_r, n_c), dtype=np.float64)
    results: list[list[CombatExpectedResult]] = [[None] * n_c for _ in range(n_r)]  # type: ignore
    for i, a_st in enumerate(ax_cands):
        for j, d_st in enumerate(al_cands):
            res = expected_combat_outcome(
                a_st, d_st,
                is_sea=is_sea,
                tile_owner_side=tile_owner_side,
                tile_vp=tile_vp,
                is_capital=is_capital,
                factory_limit=factory_limit,
                bomb_tokens=bomb_tokens,
                tile_res_cap=tile_res_cap,
                enemy_stockpile=enemy_stockpile,
                pending_builds=pending_builds,
                port_support=port_support,
                repair_budget=repair_budget,
                fast=fast,
            )
            mat[i, j] = res.payoff_axis
            results[i][j] = res

    p_r, p_c, val = solve_zero_sum_game(mat, iters=60 if fast else 200)
    # Pick best pure strategy per side (maximize expected value vs opponent Nash mix, tie-break by maximin)
    ev_r = mat @ p_c
    best_i = max(range(n_r), key=lambda i: (round(float(ev_r[i]), 6), round(float(mat[i].min()), 6), -i))
    ev_c = p_r @ mat
    best_j = min(range(n_c), key=lambda j: (round(float(ev_c[j]), 6), round(float(mat[:, j].max()), 6), j))

    # Preserve spoils sanity: if ground troops can capture an empty enemy factory with bombers,
    # ensure bombers take 空地支援 (already handled by payoff, reinforced by exact comparison).
    outcome = (ax_cands[best_i], al_cands[best_j], results[best_i][best_j], val)
    if len(_GLOBAL_BATTLE_CACHE) >= 4096:
        _GLOBAL_BATTLE_CACHE.clear()
    _GLOBAL_BATTLE_CACHE[cache_key] = outcome
    if cache is not None:
        cache[cache_key] = outcome
    return outcome


def _tile_res_cap(tile, countries) -> dict[str, int]:
    try:
        prod = _tile_production(tile, countries, strict=False)
        return {"oil": prod.oil, "iron": prod.iron, "osr": prod.osr}
    except Exception:
        bp = tile.base_production
        return {"oil": bp.oil, "iron": bp.iron, "osr": bp.osr}


def _extract_battle_context(state, tid: str, session: Mapping | None = None) -> dict:
    tile = state.tiles[tid]
    is_sea = bool(session["is_sea"]) if session is not None else bool(tile.is_sea)
    owner = next((k for k, c in state.countries.items() if tid in c.tile_ids), None)
    owner_side = _side_of(owner) if owner else None

    ax_counts: Counter = Counter()
    al_counts: Counter = Counter()
    if session is not None and session.get("tokens"):
        for tok in session["tokens"]:
            if int(tok.get("hp", 0)) > 0 and not tok.get("escaped", False):
                target = ax_counts if _side_of(tok["country_id"]) == "axis" else al_counts
                target[tok["troop"]] += 1
    else:
        for (cid, _), u in state.units.items():
            if u.tile_id != tid or u.dived or sum(u.strength.values()) <= 0:
                continue
            if is_sea and u.unit_type.value == "army":
                continue
            target = ax_counts if _side_of(cid) == "axis" else al_counts
            target.update(u.strength)

    builds: dict[str, Counter] = {"axis": Counter(), "allies": Counter()}
    for b_cid, sites in state.pending_deployments.items():
        if tid in sites:
            builds[_side_of(b_cid)].update(sites[tid])

    stocks: dict[str, dict[str, int]] = {"axis": {"oil": 0, "iron": 0, "osr": 0}, "allies": {"oil": 0, "iron": 0, "osr": 0}}
    rep_bud: dict[str, float] = {"axis": 0.0, "allies": 0.0}
    for c_cid, c_obj in state.countries.items():
        s = _side_of(c_cid)
        sp = c_obj.stockpile
        stocks[s]["oil"] += sp.oil
        stocks[s]["iron"] += sp.iron
        stocks[s]["osr"] += sp.osr
        rep_bud[s] += float(sp.oil + sp.iron + sp.osr)

    port_sup = {
        "axis": _has_port_support(tid, "axis", state.countries, state.tiles) if is_sea else False,
        "allies": _has_port_support(tid, "allies", state.countries, state.tiles) if is_sea else False,
    }
    return {
        "ax_counts": dict(ax_counts),
        "al_counts": dict(al_counts),
        "is_sea": is_sea,
        "tile_owner_side": owner_side,
        "tile_vp": int(tile.victory_points),
        "is_capital": bool(tile.is_capital),
        "factory_limit": int(tile.production_unit_limit if tile.can_produce_units else 0),
        "bomb_tokens": int(tile.bomb_tokens),
        "tile_res_cap": _tile_res_cap(tile, state.countries),
        "enemy_stockpile": stocks,
        "pending_builds": {s: dict(m) for s, m in builds.items() if m},
        "port_support": port_sup,
        "repair_budget": rep_bud,
    }


def solve_battle_stances(
    state,
    cid: str,
    tid_or_session: str | Mapping,
    *,
    cache: dict | None = None,
    deterministic: bool = True,
) -> dict:
    """Solve optimal minimax/Nash stances for country `cid` on tile `tid` (or combat session)."""
    if isinstance(tid_or_session, Mapping):
        session = tid_or_session
        tid = str(session["tile_id"])
    else:
        tid = str(tid_or_session)
        session = state.combat_sessions.get(tid)

    ctx = _extract_battle_context(state, tid, session)
    my_side = _side_of(cid)
    ax_st, al_st, expected, val_ax = _solve_battle_sides(
        ctx["ax_counts"], ctx["al_counts"],
        is_sea=ctx["is_sea"],
        tile_owner_side=ctx["tile_owner_side"],
        tile_vp=ctx["tile_vp"],
        is_capital=ctx["is_capital"],
        factory_limit=ctx["factory_limit"],
        bomb_tokens=ctx["bomb_tokens"],
        tile_res_cap=ctx["tile_res_cap"],
        enemy_stockpile=ctx["enemy_stockpile"],
        pending_builds=ctx["pending_builds"],
        port_support=ctx["port_support"],
        repair_budget=ctx["repair_budget"],
        cache=cache,
    )
    my_counts = ctx["ax_counts"] if my_side == "axis" else ctx["al_counts"]
    chosen = ax_st if my_side == "axis" else al_st
    # Filter to only troops owned by `cid` (handles multi-country alliance battles too)
    if session is not None and session.get("tokens"):
        own_counts = Counter(
            tok["troop"] for tok in session["tokens"]
            if tok["country_id"] == cid and int(tok.get("hp", 0)) > 0 and not tok.get("escaped", False)
        )
    else:
        own_counts = Counter()
        for (owner, _), u in state.units.items():
            if owner == cid and u.tile_id == tid and not u.dived:
                if ctx["is_sea"] and u.unit_type.value == "army":
                    continue
                own_counts.update(u.strength)

    stances: dict[str, dict[str, int]] = {}
    for tr, cnt in own_counts.items():
        if cnt <= 0:
            continue
        side_alloc = chosen.get(tr, {})
        if not side_alloc:
            continue
        if len(side_alloc) == 1:
            st = next(iter(side_alloc))
            stances[tr] = {st: cnt}
        elif own_counts[tr] == my_counts.get(tr, 0):
            stances[tr] = dict(side_alloc)
        else:
            # Proportional integer split matching own_counts[tr]
            rem = cnt
            alloc: dict[str, int] = {}
            items = sorted(side_alloc.items(), key=lambda x: -x[1])
            tot_side = max(1, sum(side_alloc.values()))
            for idx, (st, sc) in enumerate(items):
                take = rem if idx == len(items) - 1 else min(rem, round(cnt * sc / tot_side))
                if take > 0:
                    alloc[st] = take
                    rem -= take
            stances[tr] = alloc

    return {
        "stances": stances,
        "value": val_ax if my_side == "axis" else -val_ax,
        "expected": expected,
    }


# ---------------------------------------------------------------------------
# Exact DP hit-allocation solver (black+white synergy + force-advantage break)
# ---------------------------------------------------------------------------

def solve_hit_allocation(
    session: Mapping,
    enemy_side: str,
    stage: str,
    pending_hits: Mapping[str, int],
) -> dict | None:
    """Return optimal enemy token dict to hit with the active color via exact DP."""
    tokens = [
        tok for tok in session.get("tokens", [])
        if _side_of(tok["country_id"]) == enemy_side
        and int(tok["hp"]) > 0
        and not tok.get("escaped", False)
    ]
    active_color = next((c for c in COLORS if pending_hits.get(c, 0) > 0), None)
    if active_color is None or not tokens:
        return None

    is_sea = bool(session.get("is_sea", False))
    adv_troops = SEA_TROOPS if is_sea else LAND_TROOPS

    # Group tokens by `(troop, stance, country_id, unit_id, hp)` for compact DP state
    # Represent state as tuple of sorted `(troop, stance, hp)` counts for scoring.
    slot_meta: list[dict] = []
    # Map each unique `(troop, stance, country_id, unit_id)` to a representative token and HP list
    group_map: dict[tuple[str, str, str, str], list[dict]] = {}
    for tok in tokens:
        key = (tok["troop"], tok["stance"], tok["country_id"], tok["unit_id"])
        group_map.setdefault(key, []).append(tok)

    # Sort groups deterministically
    group_keys = sorted(group_map.keys())
    init_hps = tuple(
        tuple(sorted(int(t["hp"]) for t in group_map[k]))
        for k in group_keys
    )
    init_hits = tuple(int(pending_hits.get(c, 0)) for c in COLORS)

    def _terminal_damage_score(hps: tuple[tuple[int, ...], ...]) -> float:
        """Higher score = better for the attacker (more damage/advantage stripping)."""
        damage = 0.0
        types_alive: set[str] = set()
        for gk, hp_tuple in zip(group_keys, hps):
            tr, st, _, _ = gk
            sd = _SLOT_STATS.get((is_sea, tr, st), {})
            mhp = int(sd.get("hp", 2))
            val = UNIT_VALUE.get(tr, 1.0)
            for hp in hp_tuple:
                if tr in adv_troops:
                    types_alive.add(tr)
                if hp == 1 and mhp >= 2:
                    if tr == "SS":
                        damage -= 0.15  # forces dive but survives
                    else:
                        # Either forces 1 resource repair or dies
                        damage -= (val - REPAIR_COST)
                else:
                    damage -= val
                    if stage == "air":
                        # Surviving aircraft also fire in surface/bombing stage
                        damage -= 0.35 * float(sd.get("surface", 0))
                    if hp == 2 and mhp == 3:
                        damage += 0.05  # mild preference not to waste single hit on 3-HP unit
        # Bonus for stripping an entire enemy surface troop type (force advantage!)
        init_types = {gk[0] for gk in group_keys if gk[0] in adv_troops}
        stripped = len(init_types - types_alive)
        damage += 1.6 * stripped
        return damage

    memo: dict[tuple, tuple[float, int | None]] = {}

    def _eligible_groups(hps, color: str) -> list[int]:
        out: list[int] = []
        # Escort rule check isn't needed inside non-escort DP; attacker must pick target first
        for gi, (gk, hp_tuple) in enumerate(zip(group_keys, hps)):
            if not hp_tuple:
                continue
            tr, st, _, _ = gk
            # Only lowest HP in each (troop, stance) slot may be hit
            min_hp = hp_tuple[0]
            if stage == "air" and tr not in AIR_TROOPS:
                continue
            if stage != "air" and tr in AIR_TROOPS:
                continue
            if color == "yellow" and tr not in ("inf", "SS"):
                continue
            if color == "blue" and tr not in ("art", "CR"):
                continue
            if color == "green" and tr not in ("arm", "CV", "ftr"):
                continue
            if color == "red" and tr not in ("bmr", "BB"):
                continue
            if color == "white" and (min_hp != 1 or not _is_white_eligible(tr, st)):
                continue
            out.append(gi)
        # Engine enforces lowest-HP per (troop, stance)
        slot_min: dict[tuple[str, str], int] = {}
        for gi in out:
            sk = (group_keys[gi][0], group_keys[gi][1])
            mh = hps[gi][0]
            if sk not in slot_min or mh < slot_min[sk]:
                slot_min[sk] = mh
        return [gi for gi in out if hps[gi][0] == slot_min[(group_keys[gi][0], group_keys[gi][1])]]

    def _apply_hit_state(hps, gi: int) -> tuple[tuple[int, ...], ...]:
        cur = hps[gi]
        new_hp = cur[0] - 1
        rest = cur[1:]
        updated = tuple(sorted((new_hp, *rest))) if new_hp > 0 else rest
        return hps[:gi] + (updated,) + hps[gi + 1:]

    def _dp(hps, hits, depth: int) -> tuple[float, int | None]:
        # Skip exhausted / unallocatable colors
        c_idx = -1
        for i in range(len(COLORS)):
            if hits[i] > 0:
                if _eligible_groups(hps, COLORS[i]):
                    c_idx = i
                    break
        if c_idx < 0 or depth >= 8:
            return _terminal_damage_score(hps), None

        state_key = (hps, hits)
        cached = memo.get(state_key)
        if cached is not None:
            return cached

        col = COLORS[c_idx]
        elig = _eligible_groups(hps, col)
        # Deduplicate identical `(troop, stance, min_hp)` choices to keep branching tiny
        seen_sig: set[tuple[str, str, int]] = set()
        candidates: list[int] = []
        for gi in elig:
            sig = (group_keys[gi][0], group_keys[gi][1], hps[gi][0])
            if sig not in seen_sig:
                seen_sig.add(sig)
                candidates.append(gi)

        nxt_hits = hits[:c_idx] + (hits[c_idx] - 1,) + hits[c_idx + 1:]
        best_val = -1e18
        best_gi = candidates[0]
        for gi in candidates:
            val, _ = _dp(_apply_hit_state(hps, gi), nxt_hits, depth + 1)
            if val > best_val + 1e-12:
                best_val = val
                best_gi = gi

        res = (best_val, best_gi)
        if len(memo) < 4096:
            memo[state_key] = res
        return res

    _, best_gi = _dp(init_hps, init_hits, 0)
    if best_gi is None:
        return None
    gk = group_keys[best_gi]
    # Return the lowest-HP concrete token in that winning group
    return min(group_map[gk], key=lambda t: int(t["hp"]))


# ---------------------------------------------------------------------------
# Bombing, Escort, and Pin-Leave Micro-Solvers
# ---------------------------------------------------------------------------

def solve_bomb_target(
    targets: list,
    tile,
    pending_deployments: Mapping | None = None,
    *,
    capture_prob: float = 0.0,
) -> list:
    """Choose the optimal bombing target respecting expected territory capture."""
    res_priority = {"oil": 95.0, "iron": 80.0, "osr": 55.0}
    burn_builds = capture_prob < 0.65

    def _score(target):
        kind, key = target
        if kind == "deployment":
            base = 100.0 + 25.0 * UNIT_VALUE.get(key, 1.0)
            return ((base if burn_builds else -20.0), key)
        if kind == "resource":
            return (res_priority.get(key, 50.0), key)
        if kind == "infrastructure":
            infra_v = 90.0 if (tile.can_produce_units and tile.bomb_tokens < 3) else 65.0
            return (infra_v * (1.0 - 0.5 * capture_prob), key)
        return (0.0, key)

    return max(targets, key=_score)


def solve_escort_decision(session: Mapping, cid: str, escort: Mapping) -> bool:
    """Decide whether to intercept a capital-ship hit using CR 护航."""
    side = _side_of(cid)
    tokens = [
        t for t in session.get("tokens", [])
        if _side_of(t["country_id"]) == side and int(t.get("hp", 0)) > 0 and not t.get("escaped", False)
    ]
    target = next((t for t in tokens if t.get("token_id") == escort.get("token_id")), None)
    if target is None:
        return False
    t_hp = int(target["hp"])
    # Capital ship at hp==3 auto-heals from 2 -> 3 for free at battle end
    if t_hp >= 3:
        return False
    crs = [
        t for t in tokens
        if t["country_id"] == cid and t["troop"] == "CR" and t["stance"] == "护航"
    ]
    if not crs:
        return False
    best_cr_hp = max(int(t["hp"]) for t in crs)
    # Save a BB/CV from dying (hp==1) or dropping to hp==1 using a full-HP CR
    if t_hp == 1:
        return True
    return best_cr_hp >= 2


def choose_pin_leave(
    unit_strength: Mapping[str, int],
    must_leave: int,
    src_own_other: Mapping[str, int] | None = None,
    src_enemy: Mapping[str, int] | None = None,
    dst_own: Mapping[str, int] | None = None,
    dst_enemy: Mapping[str, int] | None = None,
) -> dict[str, int]:
    """Select the troop subset to leave behind when pinned, maximizing both front values."""
    clean = {k: int(v) for k, v in unit_strength.items() if int(v) > 0}
    total = sum(clean.values())
    if must_leave <= 0:
        return {}
    if must_leave >= total:
        return dict(clean)

    # Enumerate valid multisets for small stacks/must_leave; otherwise add smart presets
    troops = [k for k in ("inf", "art", "arm", "SS", "CR", "BB", "CV") if clean.get(k, 0) > 0]
    candidates: list[dict[str, int]] = []

    def _gen_subsets(idx: int, rem: int, cur: dict[str, int]) -> None:
        if len(candidates) >= 32:
            return
        if idx == len(troops):
            if rem == 0:
                candidates.append(dict(cur))
            return
        tr = troops[idx]
        avail = clean[tr]
        max_other = sum(clean[t] for t in troops[idx + 1:])
        lo = max(0, rem - max_other)
        hi = min(avail, rem)
        for take in range(lo, hi + 1):
            if take:
                cur[tr] = take
            elif tr in cur:
                del cur[tr]
            _gen_subsets(idx + 1, rem - take, cur)
        cur.pop(tr, None)

    _gen_subsets(0, must_leave, {})
    if not candidates:
        # Fallback: lowest-to-highest greedy
        rem = must_leave
        res = {}
        for tr in ("inf", "art", "arm", "SS", "CR", "BB", "CV"):
            take = min(rem, clean.get(tr, 0))
            if take:
                res[tr] = take
                rem -= take
        return res

    s_other = Counter(src_own_other or {})
    s_en = Counter(src_enemy or {})
    d_own = Counter(dst_own or {})
    d_en = Counter(dst_enemy or {})

    # Only ground battles use _front_value; for naval use unit-value differential
    is_ground = any(k in GROUND for k in clean)

    def _score_leave(leave: dict[str, int]) -> tuple[float, float]:
        stay = Counter(clean)
        stay.subtract(leave)
        moving = {k: int(v) for k, v in stay.items() if v > 0}
        left_c = Counter(leave)
        if not is_ground:
            mov_v = sum(UNIT_VALUE.get(k, 1.0) * v for k, v in moving.items())
            return (mov_v, -sum(UNIT_VALUE.get(k, 1.0) * v for k, v in leave.items()))
        dest_score = _front_value(d_own + Counter(moving), d_en)
        src_score = _front_value(s_other + left_c, s_en) if sum(s_en.values()) > 0 else 0.0
        mov_val = sum(UNIT_VALUE.get(k, 1.0) * v for k, v in moving.items())
        return (dest_score + 0.70 * src_score, mov_val)

    return max(candidates, key=_score_leave)


# ---------------------------------------------------------------------------
# Full-board expected conflict resolver & deterministic session applier
# ---------------------------------------------------------------------------

@dataclass
class ExpectedPostCombat:
    """Continuous expected board state after resolving all conflicts analytically."""
    expected_strength: dict[tuple[str, str], dict[str, float]]
    expected_owners: dict[str, dict[str, float]]  # tid -> {cid: prob}
    expected_builds: dict[str, dict[str, dict[str, float]]]  # cid -> tid -> {troop: count}
    expected_stress_delta: dict[str, float]
    expected_res_loss: dict[str, dict[str, float]]
    battle_payoff_axis: float


def expected_resolve_all_conflicts(state, *, solver_cache: dict | None = None, fast: bool = False) -> ExpectedPostCombat:
    """Resolve all `in_conflict` tiles analytically with zero D12 variance."""
    strength: dict[tuple[str, str], dict[str, float]] = {}
    for (cid, _), u in state.units.items():
        if sum(u.strength.values()) <= 0 or u.dived:
            continue
        key = (cid, u.tile_id)
        d = strength.setdefault(key, {})
        for tr, n in u.strength.items():
            if n > 0:
                d[tr] = d.get(tr, 0.0) + float(n)

    owners: dict[str, dict[str, float]] = {}
    for cid, c in state.countries.items():
        for tid in c.tile_ids:
            owners[tid] = {cid: 1.0}

    builds: dict[str, dict[str, dict[str, float]]] = {
        cid: {tid: {k: float(v) for k, v in m.items() if v > 0} for tid, m in sites.items() if m}
        for cid, sites in state.pending_deployments.items()
    }
    stress_delta: dict[str, float] = {cid: 0.0 for cid in state.countries}
    res_loss: dict[str, dict[str, float]] = {cid: {"oil": 0.0, "iron": 0.0, "osr": 0.0} for cid in state.countries}
    total_payoff_ax = 0.0

    # Infer representative country per side for Eastern Front / ownership transfer
    side_rep: dict[str, str] = {}
    for cid in state.countries:
        side_rep.setdefault(_side_of(cid), cid)

    for tid in sorted(state.tiles):
        tile = state.tiles[tid]
        if not tile.in_conflict or tile.conflict_flipped:
            continue
        # Only skip sea tiles that don't actually have both sides present
        ctx = _extract_battle_context(state, tid, session=None)
        if not ctx["ax_counts"] and not ctx["al_counts"]:
            continue
        if tile.is_sea and (not ctx["ax_counts"] or not ctx["al_counts"]):
            continue

        _, _, exp_res, _ = _solve_battle_sides(
            ctx["ax_counts"], ctx["al_counts"],
            is_sea=ctx["is_sea"],
            tile_owner_side=ctx["tile_owner_side"],
            tile_vp=ctx["tile_vp"],
            is_capital=ctx["is_capital"],
            factory_limit=ctx["factory_limit"],
            bomb_tokens=ctx["bomb_tokens"],
            tile_res_cap=ctx["tile_res_cap"],
            enemy_stockpile=ctx["enemy_stockpile"],
            pending_builds=ctx["pending_builds"],
            port_support=ctx["port_support"],
            repair_budget=ctx["repair_budget"],
            cache=solver_cache,
            fast=fast,
        )
        total_payoff_ax += exp_res.payoff_axis

        # Replace unit strengths on this tile with continuous expected survivors
        for (cid, utid) in list(strength):
            if utid == tid:
                if ctx["is_sea"]:
                    # Army units embarked on sea tile aren't involved in naval combat
                    for tr in list(strength[(cid, utid)]):
                        if tr not in LAND_TROOPS:
                            del strength[(cid, utid)][tr]
                else:
                    del strength[(cid, utid)]

        for side, surv_map in (("axis", exp_res.axis_survivors), ("allies", exp_res.allies_survivors)):
            rep = side_rep.get(side)
            if rep and surv_map:
                dst = strength.setdefault((rep, tid), {})
                for tr, cnt in surv_map.items():
                    dst[tr] = dst.get(tr, 0.0) + cnt

        # Update expected ownership probabilities
        if not ctx["is_sea"]:
            old_owner = next(iter(owners.get(tid, {})), None)
            ax_cid = side_rep.get("axis")
            al_cid = side_rep.get("allies")
            if exp_res.p_capture_axis > 1e-6 or exp_res.p_capture_allies > 1e-6:
                new_own: dict[str, float] = {}
                p_keep = max(0.0, 1.0 - exp_res.p_capture_axis - exp_res.p_capture_allies)
                if old_owner and p_keep > 1e-6:
                    new_own[old_owner] = p_keep
                if ax_cid and exp_res.p_capture_axis > 1e-6:
                    new_own[ax_cid] = new_own.get(ax_cid, 0.0) + exp_res.p_capture_axis
                if al_cid and exp_res.p_capture_allies > 1e-6:
                    new_own[al_cid] = new_own.get(al_cid, 0.0) + exp_res.p_capture_allies
                owners[tid] = new_own

        # Update expected bombing losses & casualty stress
        for side, cas_map in (("axis", exp_res.axis_casualties), ("allies", exp_res.allies_casualties)):
            rep = side_rep.get(side)
            if rep:
                stress_delta[rep] += sum(CASUALTY_POINTS.get(tr, 0) * n for tr, n in cas_map.items()) * 0.25
        for side, rl in exp_res.res_losses.items():
            rep = side_rep.get(side)
            if rep:
                for k, v in rl.items():
                    res_loss[rep][k] += v
        for side, bl in exp_res.bomb_losses.items():
            rep = side_rep.get(side)
            if rep and rep in builds and tid in builds[rep]:
                for tr, v in bl.items():
                    if tr in builds[rep][tid]:
                        builds[rep][tid][tr] = max(0.0, builds[rep][tid][tr] - v)

    return ExpectedPostCombat(
        expected_strength=strength,
        expected_owners=owners,
        expected_builds=builds,
        expected_stress_delta=stress_delta,
        expected_res_loss=res_loss,
        battle_payoff_axis=total_payoff_ax,
    )


def apply_expected_combat_to_session(
    session: dict,
    countries: dict,
    tiles: dict,
    pending_deployments: Mapping,
) -> tuple[dict, dict, dict, dict]:
    """Deterministically apply exact expected-value combat resolution to a live session.

    Uses largest-remainder rounding to map continuous expected surviving HP buckets
    back onto integer token HPs, enabling zero-variance `combat_mode="expected"` episodes.
    """
    tid = str(session["tile_id"])
    is_sea = bool(session["is_sea"])
    owner = next((k for k, c in countries.items() if tid in c.tile_ids), None)
    owner_side = _side_of(owner) if owner else None

    ax_stances: dict[str, dict[str, int]] = {}
    al_stances: dict[str, dict[str, int]] = {}
    for tok in session.get("tokens", []):
        if int(tok.get("hp", 0)) <= 0 or tok.get("escaped", False):
            continue
        target = ax_stances if _side_of(tok["country_id"]) == "axis" else al_stances
        m = target.setdefault(tok["troop"], {})
        m[tok["stance"]] = m.get(tok["stance"], 0) + 1

    builds: dict[str, Counter] = {"axis": Counter(), "allies": Counter()}
    for b_cid, sites in pending_deployments.items():
        if tid in sites:
            builds[_side_of(b_cid)].update(sites[tid])
    stocks: dict[str, dict[str, int]] = {"axis": {"oil": 0, "iron": 0, "osr": 0}, "allies": {"oil": 0, "iron": 0, "osr": 0}}
    rep_bud: dict[str, float] = {"axis": 0.0, "allies": 0.0}
    for c_cid, c_obj in countries.items():
        s = _side_of(c_cid)
        sp = c_obj.stockpile
        stocks[s]["oil"] += sp.oil
        stocks[s]["iron"] += sp.iron
        stocks[s]["osr"] += sp.osr
        rep_bud[s] += float(sp.oil + sp.iron + sp.osr)
    tile = tiles[tid]
    exp_res = expected_combat_outcome(
        ax_stances, al_stances,
        is_sea=is_sea,
        tile_owner_side=owner_side,
        tile_vp=int(tile.victory_points),
        is_capital=bool(tile.is_capital),
        factory_limit=int(tile.production_unit_limit if tile.can_produce_units else 0),
        bomb_tokens=int(tile.bomb_tokens),
        tile_res_cap=_tile_res_cap(tile, countries),
        enemy_stockpile=stocks,
        pending_builds={s: dict(m) for s, m in builds.items() if m},
        port_support={
            "axis": _has_port_support(tid, "axis", countries, tiles) if is_sea else False,
            "allies": _has_port_support(tid, "allies", countries, tiles) if is_sea else False,
        },
        repair_budget=rep_bud,
    )

    next_session = dict(session)
    next_tokens = [dict(t) for t in session["tokens"]]
    next_countries = dict(countries)
    next_tiles = dict(tiles)
    next_deps = {
        c: {tk: dict(tm) for tk, tm in sm.items()}
        for c, sm in pending_deployments.items()
    }

    # Deterministically assign integer token HPs matching expected survivors (largest remainder)
    for side, slot_hps in (("axis", exp_res.axis_slot_survivors), ("allies", exp_res.allies_slot_survivors)):
        for (tr, st), hp_vec in slot_hps.items():
            toks = [
                t for t in next_tokens
                if _side_of(t["country_id"]) == side and t["troop"] == tr and t["stance"] == st
                and int(t["hp"]) > 0 and not t.get("escaped", False)
            ]
            if not toks:
                continue
            mhp = int(toks[0]["max_hp"])
            n_tot = len(toks)
            # Compute deterministic rounded counts per bucket (full -> hp2 -> hp1 -> dead)
            exp_full = hp_vec[mhp - 1]
            exp_mid = hp_vec[1] if mhp == 3 else 0.0
            exp_low = hp_vec[0] if mhp >= 2 else 0.0
            n_full = min(n_tot, round(exp_full))
            n_mid = min(n_tot - n_full, round(exp_mid))
            n_low = min(n_tot - n_full - n_mid, round(exp_low))
            # If expected total survivors is ~integer, avoid accidental off-by-one
            n_alive_target = min(n_tot, max(0, round(sum(hp_vec))))
            cur_alive = n_full + n_mid + n_low
            if cur_alive < n_alive_target:
                n_low += (n_alive_target - cur_alive)
            elif cur_alive > n_alive_target:
                drop = cur_alive - n_alive_target
                d_low = min(n_low, drop)
                n_low -= d_low
                drop -= d_low
                if drop > 0:
                    d_mid = min(n_mid, drop)
                    n_mid -= d_mid
                    drop -= d_mid
                if drop > 0:
                    n_full = max(0, n_full - drop)

            for idx, tok in enumerate(toks):
                if idx < n_full:
                    tok["hp"] = mhp
                elif idx < n_full + n_mid:
                    tok["hp"] = 2
                elif idx < n_full + n_mid + n_low:
                    tok["hp"] = 1
                else:
                    tok["hp"] = 0

    # Apply expected bombing damage deterministically
    for side, bl in exp_res.bomb_losses.items():
        for b_cid in list(next_deps):
            if _side_of(b_cid) != side or tid not in next_deps[b_cid]:
                continue
            for tr, exp_cnt in bl.items():
                kill = round(exp_cnt)
                if kill > 0 and tr in next_deps[b_cid][tid]:
                    actual = min(kill, next_deps[b_cid][tid][tr])
                    next_deps[b_cid][tid][tr] -= actual
                    if next_deps[b_cid][tid][tr] <= 0:
                        del next_deps[b_cid][tid][tr]
                    losses = dict(next_session.get("bomb_casualties", {}))
                    row = dict(losses.get(b_cid, {}))
                    row[tr] = row.get(tr, 0) + actual
                    losses[b_cid] = row
                    next_session["bomb_casualties"] = losses
            if not next_deps[b_cid][tid]:
                del next_deps[b_cid][tid]
            if not next_deps[b_cid]:
                del next_deps[b_cid]

    for side, rl in exp_res.res_losses.items():
        owner_cid = next((c for c, co in next_countries.items() if tid in co.tile_ids and _side_of(c) == side), None)
        if owner_cid:
            c_obj = next_countries[owner_cid]
            sp = {"oil": c_obj.stockpile.oil, "iron": c_obj.stockpile.iron, "osr": c_obj.stockpile.osr}
            for k, exp_v in rl.items():
                sp[k] = max(0, sp[k] - round(exp_v))
            from server.warroom_server.game.models import Resources
            next_countries[owner_cid] = replace(c_obj, stockpile=Resources(**sp))

    for side, ih in exp_res.infra_hits.items():
        for _ in range(round(ih)):
            next_tiles[tid] = _apply_bomb_token(next_tiles[tid])

    next_session["tokens"] = next_tokens
    next_session["stage"] = "done"
    next_session["rolled"] = True
    next_session["pending_hits"] = {"axis": {}, "allies": {}}
    next_session["pending_bombing_black"] = {"axis": 0, "allies": 0}
    next_session.pop("pending_bombing", None)
    next_session["pending_escort_target"] = None
    next_session["note"] = "期望战损微求解器结算"
    _apply_post_combat_auto_repairs(next_session, next_countries, next_tiles)
    return next_session, next_countries, next_tiles, next_deps
