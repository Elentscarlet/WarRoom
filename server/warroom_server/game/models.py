import re
from collections.abc import Mapping, Set as AbstractSet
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

# Official War Room per-nation Command Token caps (Land / Air / Naval; total = 175).
COMMAND_TOKEN_LIMITS: dict[str, dict[UnitType, int]] = {
    "JPN": {UnitType.ARMY: 21, UnitType.AIR_FORCE: 9, UnitType.NAVY: 9},
    "UK": {UnitType.ARMY: 15, UnitType.AIR_FORCE: 8, UnitType.NAVY: 9},
    "GER": {UnitType.ARMY: 15, UnitType.AIR_FORCE: 8, UnitType.NAVY: 6},
    "USA": {UnitType.ARMY: 12, UnitType.AIR_FORCE: 9, UnitType.NAVY: 8},
    "SOV": {UnitType.ARMY: 12, UnitType.AIR_FORCE: 6, UnitType.NAVY: 3},
    "ITA": {UnitType.ARMY: 8, UnitType.AIR_FORCE: 5, UnitType.NAVY: 4},
    "CHN": {UnitType.ARMY: 8, UnitType.AIR_FORCE: 0, UnitType.NAVY: 0},
}

UNIT_TYPE_LABELS_ZH: dict[UnitType, str] = {
    UnitType.ARMY: "陆军",
    UnitType.AIR_FORCE: "空军",
    UnitType.NAVY: "海军",
}


def command_token_limit(country_id: str, unit_type: UnitType) -> int:
    limits = COMMAND_TOKEN_LIMITS.get(country_id)
    if limits is None:
        return 99
    return limits.get(unit_type, 0)


def active_command_counts(
    country_id: str,
    units: Mapping[tuple[str, str], "Unit"],
    *,
    exclude_keys: AbstractSet[tuple[str, str]] = frozenset(),
) -> dict[UnitType, int]:
    counts = {UnitType.ARMY: 0, UnitType.AIR_FORCE: 0, UnitType.NAVY: 0}
    for (owner, uid), unit in units.items():
        if owner != country_id or unit.is_carrier_air or (owner, uid) in exclude_keys:
            continue
        if sum(int(v) for v in unit.strength.values() if int(v) > 0) > 0:
            counts[unit.unit_type] = counts.get(unit.unit_type, 0) + 1
    return counts


def available_command_tokens(
    country_id: str,
    unit_type: UnitType,
    units: Mapping[tuple[str, str], "Unit"],
    *,
    exclude_keys: AbstractSet[tuple[str, str]] = frozenset(),
) -> int:
    limit = command_token_limit(country_id, unit_type)
    used = active_command_counts(country_id, units, exclude_keys=exclude_keys).get(unit_type, 0)
    return max(0, limit - used)


def command_token_status(
    country_id: str,
    units: Mapping[tuple[str, str], "Unit"],
    *,
    exclude_keys: AbstractSet[tuple[str, str]] = frozenset(),
) -> dict[str, dict[str, int]]:
    counts = active_command_counts(country_id, units, exclude_keys=exclude_keys)
    return {
        ut.value: {
            "used": counts[ut],
            "limit": (lim := command_token_limit(country_id, ut)),
            "available": max(0, lim - counts[ut]),
        }
        for ut in (UnitType.ARMY, UnitType.AIR_FORCE, UnitType.NAVY)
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
    stress: int = 0
    medals: int = 0
    max_planning_orders: int = 9
    base_max_orders: int = 9
    stockpile: Resources = field(default_factory=lambda: Resources(0, 0, 0))
    can_gain_oil: bool = True
    is_collapsed: bool = False
    reached_red_zone: bool = False


@dataclass
class Unit:
    id: str
    tile_id: str
    unit_type: UnitType
    strength: dict[str, int]
    used: bool
    is_carrier_air: bool = False
    dived: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or re.fullmatch(r"[0-9]{1,3}", self.id) is None:
            raise ValueError("Unit ID must contain 1 to 3 ASCII digits.")

        self.unit_type = UnitType(self.unit_type)
        invalid_troops = self.strength.keys() - _TROOPS_BY_UNIT_TYPE[self.unit_type]
        if invalid_troops:
            raise ValueError(f"{self.unit_type.value} cannot contain {sorted(invalid_troops)}.")

        for troop, count in self.strength.items():
            if type(count) is not int or count < 0:
                raise ValueError(f"Strength for {troop} must be a non-negative integer.")


@dataclass(frozen=True)
class Port:
    sea_tile: str
    production: Resources


@dataclass(frozen=True)
class Convoy:
    country_id: str
    sea_tile: str
    resources: Resources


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
    railway_usable: bool = True
    conflict_flipped: bool = False
    production_unit_limit: int = 0
    ports: tuple[Port, ...] = ()
    port_usable: bool = True
    convoys: tuple[Convoy, ...] = ()
    trade_resource: str | None = None
    pro_allied: bool = False
    neutral_garrison: dict[str, int] = field(default_factory=dict)
    neutral_invaded: bool = False
    is_impassable: bool = False
    is_capital: bool = False
    bomb_tokens: int = 0
