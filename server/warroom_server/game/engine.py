from collections.abc import Mapping
from dataclasses import replace
from itertools import groupby
from pathlib import Path
from random import shuffle

from ..scenarios import DEFAULT_SCENARIO, load_setup
from .economy import settle_economy as _settle_economy
from .phases import OfficerAssignments, Phase
from .state import MatchState


class GameEngine:
    """Authoritative single-match state machine."""

    def __init__(self, state: MatchState) -> None:
        self._state = state

    @property
    def state(self) -> MatchState:
        return self._state

    @classmethod
    def from_scenario(
        cls,
        players: Mapping[str, str],
        officers: OfficerAssignments,
        *,
        scenario_path: Path = DEFAULT_SCENARIO,
    ) -> "GameEngine":
        setup = load_setup(players, officers, scenario_path=scenario_path)
        state = MatchState(
            version=1,
            scenario_id=setup.scenario_id,
            round_state=setup.round_state,
            countries=setup.countries,
            tiles=setup.tiles,
            units=setup.units,
            turn_order=tuple(None for _ in setup.countries),
        )
        return cls(state)

    def settle_economy(self, player_id: str, *, expected_round: int) -> MatchState:
        result = _settle_economy(
            self._state.round_state,
            self._state.countries,
            self._state.tiles,
            player_id,
            expected_round=expected_round,
        )
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=result.round_state,
            countries=result.countries,
            planning_bids={},
            planning_orders={},
            turn_order_picker_queue=(),
            turn_order=tuple(None for _ in result.countries),
        )
        return self._state

    def submit_planning(
        self, country_id: str, oil_bid: int, orders: list[dict]
    ) -> MatchState:
        if self._state.round_state.phase != Phase.PLANNING:
            raise ValueError("Planning can only be submitted during the PLANNING phase.")
        if country_id not in self._state.countries:
            raise ValueError(f"Unknown country {country_id!r}.")
        if self._state.turn_order_picker_queue:
            raise ValueError("All players have already confirmed planning.")
        if type(oil_bid) is not int or oil_bid < 0:
            raise ValueError("Oil bid must be a non-negative integer.")

        bids = dict(self._state.planning_bids)
        bids[country_id] = oil_bid
        all_orders = dict(self._state.planning_orders)
        all_orders[country_id] = list(orders)

        picker_queue: tuple[str, ...] = ()
        turn_order = tuple(None for _ in self._state.countries)
        if set(bids) == set(self._state.countries):
            ranked_countries = sorted(bids, key=bids.__getitem__, reverse=True)
            pickers: list[str] = []
            for _, group in groupby(ranked_countries, key=bids.__getitem__):
                tied_countries = list(group)
                if len(tied_countries) > 1:
                    shuffle(tied_countries)
                pickers.extend(tied_countries)
            picker_queue = tuple(pickers)

        self._state = replace(
            self._state,
            version=self._state.version + 1,
            planning_bids=bids,
            planning_orders=all_orders,
            turn_order_picker_queue=picker_queue,
            turn_order=turn_order,
        )
        return self._state

    def cancel_planning(self, country_id: str) -> MatchState:
        if self._state.round_state.phase != Phase.PLANNING:
            raise ValueError("Planning can only be cancelled during the PLANNING phase.")
        if self._state.turn_order_picker_queue:
            raise ValueError("Cannot cancel after all players have confirmed.")
        bids = dict(self._state.planning_bids)
        bids.pop(country_id, None)
        self._state = replace(
            self._state,
            version=self._state.version + 1,
            planning_bids=bids,
        )
        return self._state

    def pick_turn_order_slot(
        self, player_id: str, country_id: str, slot_index: int
    ) -> MatchState:
        if self._state.round_state.phase != Phase.PLANNING:
            raise ValueError("Turn order can only be picked during the PLANNING phase.")
        queue = self._state.turn_order_picker_queue
        if not queue:
            raise ValueError("Waiting for all players to confirm planning first.")
        if queue[0] != country_id:
            raise ValueError(f"It is {queue[0]}'s turn to pick a turn-order slot.")
        if type(slot_index) is not int or not (0 <= slot_index < len(self._state.turn_order)):
            raise ValueError("Selected turn-order slot is out of range.")
        if self._state.turn_order[slot_index] is not None:
            raise ValueError("That turn-order slot is already occupied.")

        slots = list(self._state.turn_order)
        slots[slot_index] = country_id
        remaining = queue[1:]

        next_round_state = self._state.round_state
        if not remaining:
            next_round_state = next_round_state.advance(
                player_id,
                expected_round=next_round_state.round_number,
                expected_phase=Phase.PLANNING,
            )

        self._state = replace(
            self._state,
            version=self._state.version + 1,
            round_state=next_round_state,
            turn_order_picker_queue=remaining,
            turn_order=tuple(slots),
        )
        return self._state
