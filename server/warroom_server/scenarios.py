import json
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from .game.models import Convoy, Country, CountryStatus, Port, Resources, Tile, Unit, UnitType
from .game.morale import COUNTRY_PRESSURE_LIMITS
from .game.phases import OfficerAssignments, RoundState


_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def get_data_dir() -> Path:
    """Resolve the Warroom JSON data directory for both source and frozen builds."""
    env_dir = os.environ.get("WARROOM_DATA_DIR", "").strip()
    if env_dir:
        candidate = Path(env_dir).expanduser().resolve()
        if candidate.is_dir():
            return candidate
    if getattr(sys, "frozen", False):
        exe_data = Path(sys.executable).resolve().parent / "data"
        if exe_data.is_dir():
            return exe_data
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            bundled = Path(meipass) / "warroom" / "data"
            if bundled.is_dir():
                return bundled
    return _PROJECT_ROOT / "warroom" / "data"


DATA_DIR = get_data_dir()
DEFAULT_SCENARIO = DATA_DIR / "eastern_front.json"
DEFAULT_RAILWAYS = DATA_DIR / "railways.json"
DEFAULT_PORTS = DATA_DIR / "ports.json"
DEFAULT_CONVOYS = DATA_DIR / "convoys.json"
DEFAULT_NEUTRALS = DATA_DIR / "neutrals.json"
DEFAULT_UNITS = DATA_DIR / "units.json"


@dataclass
class InitialSetup:
    scenario_id: str
    round_state: RoundState
    countries: dict[str, Country]
    tiles: dict[str, Tile]
    units: dict[tuple[str, str], Unit]
    railways: dict[str, tuple[str, ...]]


def load_setup(
    players: Mapping[str, str],
    officers: OfficerAssignments,
    *,
    scenario_path: Path | None = None,
    common_path: Path | None = None,
    board_path: Path | None = None,
    railways_path: Path | None = None,
) -> InitialSetup:
    """Build a fresh match from the scenario and its country-to-player assignments."""
    data_dir = get_data_dir()
    if scenario_path is None:
        scenario_path = data_dir / "eastern_front.json"
    if common_path is None:
        common_path = data_dir / "common.json"
    if board_path is None:
        board_path = data_dir / "board_tiles.json"
    if railways_path is None:
        railways_path = data_dir / "railways.json"
    ports_path = data_dir / "ports.json"
    convoys_path = data_dir / "convoys.json"
    neutrals_path = data_dir / "neutrals.json"
    units_path = data_dir / "units.json"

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
    for tile_id in scenario.get("impassable_tiles", []):
        _enable_tile(owners, board_tiles, tile_id, None, is_sea=False)
    for tile_id in scenario["sea_tiles"]:
        _enable_tile(owners, board_tiles, tile_id, None, is_sea=True)

    ports_by_land: dict[str, list[dict]] = {}
    if ports_path.exists():
        for p_entry in _read_config(ports_path).get("ports", []):
            ports_by_land.setdefault(str(p_entry["land_tile"]), []).append(p_entry)

    convoys_by_sea: dict[str, list[dict]] = {}
    if convoys_path.exists():
        for c_entry in _read_config(convoys_path).get("convoys", []):
            convoys_by_sea.setdefault(str(c_entry["sea_tile"]), []).append(c_entry)

    neutrals_by_tile: dict[str, dict] = {}
    if neutrals_path.exists():
        neutrals_by_tile = dict(_read_config(neutrals_path).get("neutrals", {}))

    tiles = {
        tile_id: _make_tile(
            tile_id,
            owner,
            board_tiles[tile_id],
            common["tiles"],
            ports_by_land.get(tile_id, ()),
            convoys_by_sea.get(tile_id, ()),
            neutrals_by_tile.get(tile_id),
        )
        for tile_id, owner in owners.items()
    }
    for sea_a, sea_b in (("M-3", "M-5"), ("P-7", "A-12")):
        if sea_a in tiles and sea_b in tiles:
            if sea_b not in tiles[sea_a].neighbor_ids:
                tiles[sea_a].neighbor_ids.append(sea_b)
            if sea_a not in tiles[sea_b].neighbor_ids:
                tiles[sea_b].neighbor_ids.append(sea_a)

    global_units_by_country: dict[str, list[dict]] = {}
    if units_path.exists():
        global_units_by_country = dict(_read_config(units_path).get("units", {}))

    countries: dict[str, Country] = {}
    units: dict[tuple[str, str], Unit] = {}
    for country_id, entry in scenario_countries.items():
        unit_ids: list[str] = []
        raw_units = entry.get("units")
        if raw_units is None:
            raw_units = [
                u for u in global_units_by_country.get(country_id, [])
                if u.get("tile_id") in owners
            ]
        for data in raw_units:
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

        default_max_orders = 9
        if country_id in ("CHN", "ITA"):
            default_max_orders = 6
        elif country_id in ("USA", "UK") and scenario["id"] != "global_war":
            default_max_orders = 6
        base_orders = _nonnegative_int(entry.get("max_planning_orders", default_max_orders))
        raw_limit = _nonnegative_int(entry["pressure_limit"])
        pressure_limit = raw_limit if raw_limit > 0 else COUNTRY_PRESSURE_LIMITS.get(country_id, 0)
        countries[country_id] = Country(
            player_id=players[country_id],
            status=CountryStatus.START,
            income=Resources(0, 0, 0),
            unit_ids=unit_ids,
            tile_ids=list(entry["controlled_tiles"]),
            pressure_limit=pressure_limit,
            max_planning_orders=base_orders,
            base_max_orders=base_orders,
            stockpile=_resources(entry["initial_stockpile"]),
            can_gain_oil=common["countries"][country_id].get("can_gain_oil", True),
        )

    from dataclasses import replace as _dc_replace
    from .game.movement import are_enemies as _are_enemies

    pact_active = "SOV" in countries and "JPN" in countries
    countries_by_tile: dict[str, set[str]] = {}
    for (cid, _), unit in units.items():
        if sum(unit.strength.values()) > 0:
            countries_by_tile.setdefault(unit.tile_id, set()).add(cid)
    for tid, present_set in countries_by_tile.items():
        present = list(present_set)
        if any(
            _are_enemies(present[i], present[j], pact_active=pact_active)
            for i in range(len(present))
            for j in range(i + 1, len(present))
        ):
            tiles[tid] = _dc_replace(tiles[tid], in_conflict=True, conflict_flipped=True)

    railways = _load_railways(railways_path, set(tiles))
    return InitialSetup(scenario["id"], RoundState(officers), countries, tiles, units, railways)


def _load_railways(path: Path, enabled_tiles: set[str]) -> dict[str, tuple[str, ...]]:
    if not path.exists():
        return {}
    data = _read_config(path)
    raw_adj = data.get("adjacency", {})
    railways: dict[str, tuple[str, ...]] = {}
    for tile_id, neighbors in raw_adj.items():
        if tile_id not in enabled_tiles:
            continue
        filtered = tuple(nb for nb in neighbors if nb in enabled_tiles)
        if filtered:
            railways[tile_id] = filtered
    return railways


def _read_config(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or data.get("version") not in (1, 1.0):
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
    tile_id: str,
    owner: str | None,
    board_tile: dict,
    shared_tiles: Mapping[str, dict],
    port_entries: Sequence[Mapping] = (),
    convoy_entries: Sequence[Mapping] = (),
    neutral_entry: Mapping | None = None,
) -> Tile:
    is_sea = board_tile["kind"] == "sea"
    is_impassable = (
        board_tile.get("terrain") == "impassable"
        or board_tile.get("faction") == "Impassable"
    )
    if not is_sea and not is_impassable and owner is not None and tile_id not in shared_tiles:
        raise ValueError(f"Tile {tile_id} lacks shared production data.")
    definition = shared_tiles.get(tile_id, {})
    conflict_production = definition.get("conflict_production")
    can_produce_units = definition.get("can_produce_units", False)
    if type(can_produce_units) is not bool:
        raise ValueError(f"Tile {tile_id} production flag must be a boolean.")
    vp = _nonnegative_int(definition.get("victory_points", 0))
    prod_limit = (
        _nonnegative_int(definition.get("production_unit_limit", vp))
        if can_produce_units
        else 0
    )
    is_capital = bool(definition.get("is_capital", tile_id in {"G1", "T1", "J1", "R1", "B1", "U1", "C1"}))
    base_prod_raw = definition.get("base_production")
    base_prod_res = (
        Resources(0, 0, 0)
        if (is_sea or is_impassable or base_prod_raw is None)
        else _resources(base_prod_raw)
    )
    if conflict_production is not None:
        conflict_prod_res = _resources(conflict_production)
    elif is_sea or is_impassable:
        conflict_prod_res = None
    elif base_prod_res.oil > 0:
        conflict_prod_res = Resources(base_prod_res.oil - 1, base_prod_res.iron, base_prod_res.osr)
    elif base_prod_res.iron > 0:
        conflict_prod_res = Resources(base_prod_res.oil, base_prod_res.iron - 1, base_prod_res.osr)
    elif base_prod_res.osr > 0:
        conflict_prod_res = Resources(base_prod_res.oil, base_prod_res.iron, base_prod_res.osr - 1)
    else:
        conflict_prod_res = Resources(0, 0, 0)
    return Tile(
        id=tile_id,
        neighbor_ids=list(board_tile.get("neighbors", [])),
        victory_points=vp,
        base_production=base_prod_res,
        can_produce_units=can_produce_units,
        in_conflict=False,
        conflict_production=conflict_prod_res,
        original_country_id=owner,
        is_sea=is_sea,
        production_unit_limit=prod_limit,
        ports=tuple(
            Port(str(pe["sea_tile"]), _resources(pe["resources"]))
            for pe in port_entries
        ),
        port_usable=True,
        convoys=tuple(
            Convoy(str(ce["country_id"]), str(ce["sea_tile"]), _resources(ce["resources"]))
            for ce in convoy_entries
        ),
        trade_resource=neutral_entry.get("trade_resource") if neutral_entry else None,
        pro_allied=bool(neutral_entry.get("pro_allied", False)) if neutral_entry else False,
        neutral_garrison=dict(neutral_entry.get("garrison", {})) if neutral_entry else {},
        is_impassable=is_impassable,
        is_capital=is_capital,
    )


def _resources(values: Mapping[str, int]) -> Resources:
    return Resources(*(_nonnegative_int(values[key]) for key in ("oil", "iron", "osr")))


def _nonnegative_int(value: int) -> int:
    if type(value) is not int or value < 0:
        raise ValueError("Expected a non-negative integer.")
    return value
