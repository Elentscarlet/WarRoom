"""NumPy-only solo controller for the German 20 / Soviet 6 Eastern Front model."""

import hashlib
from functools import lru_cache
from pathlib import Path

from .player import Player
from .search import load

WEIGHTS = Path(__file__).with_name("v33_best.npz")


@lru_cache(maxsize=1)
def live_models():
    return load(WEIGHTS)


def live_player(state, cid, last_bid):
    # Solo saves redact pending bids and orders. Recreate the same mixed strategy
    # draw on reload without advancing combat dice or sharing RNG across matches.
    key = f"rl_v33/{state.match_id}/{state.round_state.round_number}/{cid}"
    seed = int.from_bytes(hashlib.sha256(key.encode()).digest()[:16], "big")
    player = Player(live_models(), seed)
    player.last_bid = last_bid
    return player
