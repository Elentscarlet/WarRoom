import re
from dataclasses import dataclass, field
from enum import Enum


class CountryStatus(str, Enum):
    START = "start"
    LABOR_AND_CIVIL_UNREST = "labor_and_civil_unrest"
    DYSFUNCTIONAL_INFRASTRUCTURE = "dysfunctional_infrastructure"
    SUPPLY_LINES_DISRUPTED = "supply_lines_disrupted"
    ECONOMIC_COLLAPSE = "economic_collapse"
    MASS_DESERTIONS = "mass_desertions"


class UnitType(str, Enum):
    ARMY = "army"
    NAVY = "navy"
    AIR_FORCE = "air_force"


_TROOPS_BY_UNIT_TYPE = {
    UnitType.ARMY: frozenset({"inf", "art", "arm"}),
    UnitType.NAVY: frozenset({"BB", "CV", "CR", "SS"}),
    UnitType.AIR_FORCE: frozenset({"ftr", "bmr"}),
}


@dataclass
class Resources:
    oil: int
    iron: int
    osr: int

    def __add__(self, other: "Resources") -> "Resources":
        return Resources(self.oil + other.oil, self.iron + other.iron, self.osr + other.osr)


@dataclass
class Country:
    player_id: str
    status: CountryStatus
    income: Resources
    unit_ids: list[str]
    tile_ids: list[str]
    pressure_limit: int
    stockpile: Resources = field(default_factory=lambda: Resources(0, 0, 0))
    can_gain_oil: bool = True
    is_collapsed: bool = False


@dataclass
class Unit:
    id: str
    tile_id: str
    unit_type: UnitType
    strength: dict[str, int]
    used: bool

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or re.fullmatch(r"[0-9]{2}", self.id) is None:
            raise ValueError("Unit ID must contain exactly two ASCII digits.")

        self.unit_type = UnitType(self.unit_type)
        invalid_troops = self.strength.keys() - _TROOPS_BY_UNIT_TYPE[self.unit_type]
        if invalid_troops:
            raise ValueError(f"{self.unit_type.value} cannot contain {sorted(invalid_troops)}.")

        for troop, count in self.strength.items():
            if type(count) is not int or count < 0:
                raise ValueError(f"Strength for {troop} must be a non-negative integer.")


@dataclass
class Tile:
    id: str
    neighbor_ids: list[str]
    victory_points: int
    base_production: Resources
    can_produce_units: bool
    in_conflict: bool
    conflict_production: Resources | None = None
    original_country_id: str | None = None
    is_sea: bool = False
