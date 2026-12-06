import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .game.models import Country, CountryStatus, Resources, Tile, Unit, UnitType
from .game.phases import OfficerAssignments, RoundState


_PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SCENARIO = _PROJECT_ROOT / "warroom/data/eastern_front.json"


@dataclass
class InitialSetup:
    scenario_id: str
    round_state: RoundState
    countries: dict[str, Country]
    tiles: dict[str, Tile]
    units: dict[tuple[str, str], Unit]


def load_setup(
    players: Mapping[str, str],
    officers: OfficerAssignments,
    *,
    scenario_path: Path = DEFAULT_SCENARIO,
    common_path: Path = _PROJECT_ROOT / "warroom/data/common.json",
    board_path: Path = _PROJECT_ROOT / "warroom/data/board_tiles.json",
) -> InitialSetup:
    """Build a fresh match from the scenario and its country-to-player assignments."""
    scenario = _read_config(scenario_path)
    common = _read_config(common_path)
    board = _read_config(board_path)
    board_tiles = {entry["id"]: entry for entry in board["tiles"]}
    scenario_countries = scenario["countries"]
    if set(players) != set(scenario_countries) or any(
        not isinstance(player, str) or not player.strip() for player in players.values()
    ):
        raise ValueError("Assign a player to each participating country.")
    if any(
        officer is not None and officer not in players.values()
        for officer in (officers.scheduler, officers.planning, officers.combat,
                        officers.economy_morale_production)
    ):
        raise ValueError("All officers must be participating players.")

    owners: dict[str, str | None] = {}
    sea_ids = set(scenario["sea_tiles"])
    for country_id, entry in scenario_countries.items():
        if country_id not in common["countries"]:
            raise ValueError(f"Unknown country {country_id}.")
        for tile_id in entry["controlled_tiles"]:
            _enable_tile(owners, board_tiles, tile_id, country_id, is_sea=False)
    for tile_id in scenario["neutral_tiles"]:
        _enable_tile(owners, board_tiles, tile_id, None, is_sea=False)
    for tile_id in scenario["sea_tiles"]:
        _enable_tile(owners, board_tiles, tile_id, None, is_sea=True)

    tiles = {
        tile_id: _make_tile(tile_id, owner, board_tiles[tile_id], common["tiles"])
        for tile_id, owner in owners.items()
    }

    countries: dict[str, Country] = {}
    units: dict[tuple[str, str], Unit] = {}
    for country_id, entry in scenario_countries.items():
        unit_ids: list[str] = []
        for data in entry["units"]:
            unit = Unit(data["id"], data["tile_id"], UnitType(data["unit_type"]),
                        data["strength"], used=False)
            unit_key = (country_id, unit.id)
            if unit_key in units:
                raise ValueError(f"Duplicate unit {country_id}/{unit.id}.")
            if unit.tile_id not in owners:
                raise ValueError(f"Unit {country_id}/{unit.id} starts on a disabled tile.")
            if (unit.unit_type == UnitType.NAVY) != (unit.tile_id in sea_ids):
                raise ValueError(f"Unit {country_id}/{unit.id} has an invalid starting terrain.")
            units[unit_key] = unit
            unit_ids.append(unit.id)

        countries[country_id] = Country(
            player_id=players[country_id],
            status=CountryStatus.START,
            income=Resources(0, 0, 0),
            unit_ids=unit_ids,
            tile_ids=list(entry["controlled_tiles"]),
            pressure_limit=_nonnegative_int(entry["pressure_limit"]),
            stockpile=_resources(entry["initial_stockpile"]),
            can_gain_oil=common["countries"][country_id].get("can_gain_oil", True),
        )

    return InitialSetup(scenario["id"], RoundState(officers), countries, tiles, units)


def _read_config(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError(f"Unsupported configuration version in {path}.")
    return data


def _enable_tile(
    owners: dict[str, str | None],
    board_tiles: Mapping[str, dict],
    tile_id: str,
    owner: str | None,
    *,
    is_sea: bool,
) -> None:
    if tile_id not in board_tiles or tile_id in owners:
        raise ValueError(f"Unknown or duplicate enabled tile {tile_id}.")
    if (board_tiles[tile_id]["kind"] == "sea") != is_sea:
        raise ValueError(f"Tile {tile_id} is in the wrong land or sea list.")
    owners[tile_id] = owner


def _make_tile(
    tile_id: str, owner: str | None, board_tile: dict, shared_tiles: Mapping[str, dict]
) -> Tile:
    is_sea = board_tile["kind"] == "sea"
    if not is_sea and tile_id not in shared_tiles:
        raise ValueError(f"Tile {tile_id} lacks shared production data.")
    definition = shared_tiles.get(tile_id, {})
    conflict_production = definition.get("conflict_production")
    can_produce_units = definition.get("can_produce_units", False)
    if type(can_produce_units) is not bool:
        raise ValueError(f"Tile {tile_id} production flag must be a boolean.")
    return Tile(
        id=tile_id,
        neighbor_ids=list(board_tile.get("neighbors", [])),
        victory_points=_nonnegative_int(definition.get("victory_points", 0)),
        base_production=(
            Resources(0, 0, 0) if is_sea else _resources(definition["base_production"])
        ),
        can_produce_units=can_produce_units,
        in_conflict=False,
        conflict_production=(
            _resources(conflict_production) if conflict_production is not None else None
        ),
        original_country_id=owner,
        is_sea=is_sea,
    )


def _resources(values: Mapping[str, int]) -> Resources:
    return Resources(*(_nonnegative_int(values[key]) for key in ("oil", "iron", "osr")))


def _nonnegative_int(value: int) -> int:
    if type(value) is not int or value < 0:
        raise ValueError("Expected a non-negative integer.")
    return value
