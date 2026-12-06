from dataclasses import dataclass, field

from .models import Country, Resources, Tile, Unit
from .phases import RoundState


def _resources_to_dict(resources: Resources) -> dict[str, int]:
    return {
        "oil": resources.oil,
        "iron": resources.iron,
        "osr": resources.osr,
    }


@dataclass(frozen=True)
class MatchState:
    version: int
    scenario_id: str
    round_state: RoundState
    countries: dict[str, Country]
    tiles: dict[str, Tile]
    units: dict[tuple[str, str], Unit]
    planning_bids: dict[str, int] = field(default_factory=dict)
    planning_orders: dict[str, list[dict]] = field(default_factory=dict)
    turn_order_picker_queue: tuple[str, ...] = ()
    turn_order: tuple[str | None, ...] = ()

    def to_snapshot(self) -> dict:
        return {
            "version": self.version,
            "scenario_id": self.scenario_id,
            "round_number": self.round_state.round_number,
            "phase": self.round_state.phase.name,
            "phase_index": int(self.round_state.phase),
            "player_count": len(self.countries),
            "confirmed_countries": list(self.planning_bids.keys()),
            "planning_bids": dict(self.planning_bids),
            "turn_order": list(self.turn_order),
            "pending_turn_order_country": (
                self.turn_order_picker_queue[0] if self.turn_order_picker_queue else None
            ),
            "countries": {
                country_id: {
                    "player_id": country.player_id,
                    "status": country.status.value,
                    "income": _resources_to_dict(country.income),
                    "stockpile": _resources_to_dict(country.stockpile),
                    "tile_ids": list(country.tile_ids),
                    "unit_ids": list(country.unit_ids),
                    "pressure_limit": country.pressure_limit,
                    "can_gain_oil": country.can_gain_oil,
                    "is_collapsed": country.is_collapsed,
                }
                for country_id, country in self.countries.items()
            },
        }
