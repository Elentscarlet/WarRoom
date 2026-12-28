"""Human Eastern Front openings shared by evaluation and opponent pools."""

from pathlib import Path

from rl.east_v3 import env as e
from server.warroom_server.ai import manager

from .player import Player

DEFAULT_WEIGHTS = Path("dist/v33_anchored/v33_best.npz")
V33_HASH = "a1a8b6d161e1058a3d5da88ae864042634a17dfcd986ecaea406fc6567475cc3"
OPENINGS = {
    "r6": "21-R6,11-R6,29-R6,67-R6,66-R6,34-R6,58-R6,26-R6,13-R5",
    "r6_g9": "26-R6,34-R6,58-R6,66-R6,21-R6,11-R6,13-R5,29-G9,67-G9",
}
G9_BIDS = {"r6_g9": 3, "r6_g9_4": 4, "r6_g9_5": 5}
GERMAN_OPENINGS = {
    "ger_r6_0": (0, "11-G6,48-G4,22-G4,33-G6,61-R6,14-R6,15-R6,16-R6"),
    "ger_r5_0": (0, "11-G5,48-G4,37-R5,33-G6,61-R5,14-R5,15-R5,16-R5"),
    "ger_r4_r6_3": (3, "22-R4,11-R4,48-G6,61-R6,37-R5,14-R6,15-R6,16-R6"),
}


def opening(name):
    if name == "free":
        return {}
    if name in GERMAN_OPENINGS:
        country = "GER"
        bid, moves = GERMAN_OPENINGS[name]
    else:
        country = "SOV"
        bid = G9_BIDS.get(name, 3)
        moves = OPENINGS["r6_g9" if name in G9_BIDS else name]
    orders = []
    for move in moves.split(","):
        uid, tile = move.split("-")
        orders.append({"unit_id": uid, "to_tile_id": tile})
    return {country: {"oil_bid": bid, "orders": orders}}


class OpeningPlayer(Player):
    """Preserve the written first-turn sequence, then hand everything to V3.3."""

    def __init__(self, models, seed, name):
        super().__init__(models, seed if self.country == "GER" else [seed, 1])
        self.plans = opening(name)
        if self.plans and self.country not in self.plans:
            raise ValueError(f"{name} cannot be played by {self.country}")

    def act(self, engine, cid):
        s = engine.state
        if self.plans and s.round_state.round_number == 1 and s.round_state.phase == e.Phase.MOVEMENT:
            manager._step(engine, cid, adaptive=True)
            return
        super().act(engine, cid)


class SovietPlayer(OpeningPlayer):
    country = "SOV"


class GermanPlayer(OpeningPlayer):
    country = "GER"
