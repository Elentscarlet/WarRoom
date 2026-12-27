from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, replace

from .models import Country, Tile, Unit, UnitType, available_command_tokens
from .phases import Phase, RoundState

AXIS_COUNTRIES = frozenset({"GER", "ITA", "JPN"})
ALLIED_COUNTRIES = frozenset({"SOV", "UK", "USA", "CHN"})

_PIN_PRIORITY = {
    UnitType.ARMY: ("inf", "art", "arm"),
    UnitType.NAVY: ("SS", "CR", "BB", "CV"),
}


@dataclass(frozen=True)
class MovementResult:
    round_state: RoundState
    countries: dict[str, Country]
    units: dict[tuple[str, str], Unit]
    tiles: dict[str, Tile]
    movement_log: tuple[dict, ...]
    neutral_defense_units: tuple[tuple[str, str], ...] = ()


def update_conflict_markers(
    tiles: Mapping[str, Tile],
    units: Mapping[tuple[str, str], Unit],
    countries: Mapping[str, Country] | None = None,
    *,
    pact_active: bool = False,
    ignore_used_air: bool = False,
) -> dict[str, Tile]:
    """Mark tiles that contain units from opposing warring sides as in_conflict."""
    countries_by_tile: dict[str, set[str]] = {}
    for (country_id, _), unit in units.items():
        if unit.dived:
            continue
        if ignore_used_air and unit.unit_type == UnitType.AIR_FORCE and unit.used:
            continue
        if _unit_total_strength(unit) > 0:
            countries_by_tile.setdefault(unit.tile_id, set()).add(country_id)

    owner_by_tile: dict[str, str] = {}
    if countries is not None:
        for cid, c in countries.items():
            for ltid in c.tile_ids:
                owner_by_tile[ltid] = cid

    updated_tiles: dict[str, Tile] = {}
    for tid, tile in tiles.items():
        present = list(countries_by_tile.get(tid, ()))
        has_conflict = any(
            are_enemies(present[i], present[j], pact_active=pact_active)
            for i in range(len(present))
            for j in range(i + 1, len(present))
        )
        if not has_conflict and not tile.is_sea and not tile.is_impassable and countries is not None:
            l_owner = owner_by_tile.get(tid)
            if l_owner is not None:
                has_enemy_attacker = any(
                    u.tile_id == tid
                    and u.unit_type in (UnitType.ARMY, UnitType.AIR_FORCE)
                    and not (ignore_used_air and u.unit_type == UnitType.AIR_FORCE and u.used)
                    and _unit_total_strength(u) > 0
                    and are_enemies(uc, l_owner, pact_active=pact_active)
                    for (uc, _), u in units.items()
                )
                if has_enemy_attacker:
                    has_conflict = True

        updated_tiles[tid] = replace(
            tile,
            in_conflict=has_conflict,
            conflict_flipped=(tile.conflict_flipped if has_conflict else False),
        )
    return updated_tiles


def are_enemies(country_a: str, country_b: str, *, pact_active: bool = False) -> bool:
    if country_a == country_b:
        return False
    if pact_active and {country_a, country_b} == {"SOV", "JPN"}:
        return False
    if country_a in AXIS_COUNTRIES and country_b in AXIS_COUNTRIES:
        return False
    if country_a in ALLIED_COUNTRIES and country_b in ALLIED_COUNTRIES:
        return False
    return True


_NARROW_PASSAGE_REQUIREMENTS: dict[frozenset[str], tuple[str, ...]] = {
    frozenset({"A-12", "P-7"}): ("N2",),
    frozenset({"M-3", "M-5"}): ("B5",),
    frozenset({"A-5", "A-6"}): ("G2", "G10"),
    frozenset({"A-15", "M-1"}): ("B3",),
    frozenset({"I-9", "P-15"}): ("J9",),
    frozenset({"M-3", "M-4"}): ("N14",),
}


def _tile_owner(tile_id: str, countries: Mapping[str, Country]) -> str | None:
    for cid, c in countries.items():
        if tile_id in c.tile_ids:
            return cid
    return None


def can_cross_sea_passage(
    from_id: str,
    to_id: str,
    country_id: str,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    scenario_id: str = "",
) -> bool:
    pair = frozenset({from_id, to_id})
    req_tiles = _NARROW_PASSAGE_REQUIREMENTS.get(pair)
    if req_tiles is None:
        return True
    if pair == frozenset({"A-5", "A-6"}) and scenario_id == "eastern_front":
        return country_id == "GER"
    for req_tid in req_tiles:
        owner = _tile_owner(req_tid, countries)
        if owner is not None:
            if are_enemies(country_id, owner):
                return False
        else:
            req_tile = tiles.get(req_tid)
            if req_tile is not None and req_tile.pro_allied and country_id in ALLIED_COUNTRIES:
                continue
            return False
    return True


def valid_sub_retreat_tiles(
    tile_id: str,
    country_id: str,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    scenario_id: str = "",
) -> list[str]:
    """Return adjacent sea tiles reachable by an escaped (crash-dived) submarine."""
    tile = tiles.get(tile_id)
    if tile is None or not tile.is_sea:
        return []
    out: list[str] = []
    for nid in tile.neighbor_ids:
        ntile = tiles.get(nid)
        if ntile is None or not ntile.is_sea or ntile.is_impassable:
            continue
        if can_cross_sea_passage(tile_id, nid, country_id, countries, tiles, scenario_id):
            out.append(nid)
    return sorted(out)


# The map starts with these territories occupied, not controlled by their original nations.
RESTORE_TO = {"G6": "SOV", "G7": "SOV", "J3": "CHN", "J4": "CHN", "J5": "CHN"}


def allied_restrictions(countries, tiles, units):
    """Movement and landing exclusions from the two independent Allied agreements."""
    sov = countries.get("SOV")
    if not sov or sov.reached_red_zone:
        return {}, {}
    china = countries.get("CHN")
    land, air = {}, {}
    if china and not china.reached_red_zone:
        for cid, other in (("CHN", "SOV"), ("SOV", "CHN")):
            owned = countries[other].tile_ids
            restricted = [
                tid for tid in owned if tid in tiles
                and RESTORE_TO.get(tid, tiles[tid].original_country_id) == other
            ]
            land[cid] = restricted
            air[cid] = list(restricted)
    axis_land = {u.tile_id for (cid, _), u in units.items()
                 if cid in AXIS_COUNTRIES and u.unit_type == UnitType.ARMY and _unit_total_strength(u)}
    original = [tid for tid, tile in tiles.items()
                if RESTORE_TO.get(tid, tile.original_country_id) == "SOV"]
    for cid in ("USA", "UK"):
        if cid in countries:
            land[cid] = [tid for tid in original if tid in sov.tile_ids and tid not in axis_land]
            air[cid] = original
    return land, air


def _pact_blocks_tile(
    country_id: str,
    start_owner: str | None,
    target_tile: Tile,
    countries: Mapping[str, Country],
    pact_active: bool,
) -> bool:
    if not pact_active or target_tile.is_sea:
        return False
    target_owner = _tile_owner(target_tile.id, countries)
    if target_owner is None:
        return False
    if country_id == "SOV" and target_owner == "JPN":
        return True
    if country_id == "JPN" and target_owner == "SOV":
        return True
    if country_id in ALLIED_COUNTRIES and start_owner == "SOV" and target_owner == "JPN":
        return True
    if country_id in AXIS_COUNTRIES and start_owner == "JPN" and target_owner == "SOV":
        return True
    return False


def _unit_total_strength(unit: Unit) -> int:
    return sum(unit.strength.values())


def _has_enemy_units_on_tile(
    tile_id: str,
    country_id: str,
    units: Mapping[tuple[str, str], Unit],
    *,
    pact_active: bool = False,
) -> bool:
    return any(
        u.tile_id == tile_id
        and are_enemies(country_id, uc, pact_active=pact_active)
        and _unit_total_strength(u) > 0
        for (uc, _), u in units.items()
    )


def _has_enemy_land_units_on_tile(
    tile_id: str,
    country_id: str,
    units: Mapping[tuple[str, str], Unit],
    *,
    pact_active: bool = False,
) -> bool:
    return any(
        u.tile_id == tile_id
        and u.unit_type == UnitType.ARMY
        and are_enemies(country_id, uc, pact_active=pact_active)
        and _unit_total_strength(u) > 0
        for (uc, _), u in units.items()
    )


def is_railway_tile_usable(
    tile_id: str,
    country_id: str,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    units: Mapping[tuple[str, str], Unit],
    *,
    pact_active: bool = False,
) -> bool:
    tile = tiles.get(tile_id)
    if tile is None or tile.is_sea or not tile.railway_usable:
        return False
    owner = _tile_owner(tile_id, countries)
    if owner is None or are_enemies(country_id, owner):
        return False
    return not _has_enemy_land_units_on_tile(tile_id, country_id, units, pact_active=pact_active)


def find_usable_railway_path(
    start_tile_id: str,
    goal_tile_id: str,
    country_id: str,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    units: Mapping[tuple[str, str], Unit],
    railways: Mapping[str, tuple[str, ...]],
    *,
    pact_active: bool = False,
) -> list[str] | None:
    if start_tile_id == goal_tile_id:
        return None
    if country_id not in countries:
        return None
    start_tile = tiles.get(start_tile_id)
    if start_tile is None or start_tile.is_sea or not start_tile.railway_usable:
        return None
    start_owner = _tile_owner(start_tile_id, countries)
    if start_owner is None or are_enemies(country_id, start_owner):
        return None
    forbidden = allied_restrictions(countries, tiles, units)[0].get(country_id, ())
    if not is_railway_tile_usable(
        goal_tile_id, country_id, countries, tiles, units, pact_active=pact_active
    ):
        return None

    queue: deque[list[str]] = deque([[start_tile_id]])
    visited = {start_tile_id}
    while queue:
        path = queue.popleft()
        curr = path[-1]
        for nxt in railways.get(curr, ()):
            if nxt in visited or nxt in forbidden:
                continue
            if not is_railway_tile_usable(
                nxt, country_id, countries, tiles, units, pact_active=pact_active
            ):
                continue
            new_path = path + [nxt]
            if nxt == goal_tile_id:
                return new_path
            visited.add(nxt)
            queue.append(new_path)
    return None


def _required_pinned_troops(
    unit: Unit,
    country_id: str,
    tile: Tile,
    units: Mapping[tuple[str, str], Unit],
    *,
    pact_active: bool = False,
    next_tile: Tile | None = None,
    countries: Mapping[str, Country] | None = None,
) -> int:
    if unit.unit_type == UnitType.AIR_FORCE:
        return 0

    unit_troops = _unit_total_strength(unit)
    if unit_troops <= 0:
        return 0

    transport = tile.is_sea and unit.unit_type == UnitType.ARMY
    # Direct landing depends on control, even on an embattled coast.
    if (transport and next_tile is not None and not next_tile.is_sea
            and not next_tile.is_impassable and next_tile.id in tile.neighbor_ids
            and countries is not None):
        owner = _tile_owner(next_tile.id, countries)
        if owner is not None and not are_enemies(country_id, owner, pact_active=False):
            return 0

    # On water only ships contribute to either side, regardless of what is moving.
    pin_type = UnitType.NAVY if tile.is_sea else UnitType.ARMY
    enemy_count = 0
    friendly_count = 0
    for (uc, _), other in units.items():
        if other.tile_id != tile.id or other.unit_type != pin_type:
            continue
        other_troops = _unit_total_strength(other)
        if other_troops <= 0:
            continue
        if are_enemies(country_id, uc, pact_active=pact_active):
            enemy_count += other_troops
        elif not are_enemies(country_id, uc, pact_active=False):
            friendly_count += other_troops

    if transport:
        return unit_troops if enemy_count > friendly_count else 0

    other_friendly = friendly_count - unit_troops
    must_leave = max(0, enemy_count - other_friendly)
    return min(unit_troops, must_leave)


def _next_unit_id(country: Country) -> str:
    used_ids = set(country.unit_ids)
    for num in range(1, 100):
        candidate = f"{num:02d}"
        if candidate not in used_ids:
            return candidate
    raise ValueError(f"No available 2-digit unit IDs for {country.player_id}.")


def _choose_leave_strength(
    unit: Unit, must_leave: int, requested: Mapping[str, int] | None
) -> dict[str, int]:
    if requested is not None:
        if (
            isinstance(requested, Mapping)
            and sum(int(v) for v in requested.values()) == must_leave
            and all(
                type(v) is int and 0 <= v <= unit.strength.get(k, 0)
                for k, v in requested.items()
            )
        ):
            return {k: v for k, v in requested.items() if v > 0}

    remaining = must_leave
    leave: dict[str, int] = {}
    order = list(_PIN_PRIORITY.get(unit.unit_type, ())) + [
        k for k in unit.strength if k not in _PIN_PRIORITY.get(unit.unit_type, ())
    ]
    for troop in order:
        if remaining <= 0:
            break
        avail = unit.strength.get(troop, 0)
        if avail <= 0:
            continue
        take = min(avail, remaining)
        leave[troop] = take
        remaining -= take
    return leave


def _find_step_path(
    start_id: str,
    goal_id: str,
    max_steps: int,
    tiles: Mapping[str, Tile],
    allowed_step: callable,
    explicit_path: list[str] | None,
) -> list[str] | None:
    if explicit_path is not None:
        if (
            len(explicit_path) < 2
            or len(explicit_path) - 1 > max_steps
            or explicit_path[0] != start_id
            or explicit_path[-1] != goal_id
        ):
            return None
        for idx in range(len(explicit_path) - 1):
            u, v = explicit_path[idx], explicit_path[idx + 1]
            if u not in tiles or v not in tiles or v not in tiles[u].neighbor_ids:
                return None
            if not allowed_step(idx + 1, tiles[u], tiles[v]):
                return None
        return list(explicit_path)

    queue: deque[list[str]] = deque([[start_id]])
    while queue:
        path = queue.popleft()
        steps_used = len(path) - 1
        if steps_used >= max_steps:
            continue
        curr = path[-1]
        for nxt in tiles[curr].neighbor_ids:
            if nxt not in tiles or nxt in path:
                continue
            if not allowed_step(steps_used + 1, tiles[curr], tiles[nxt]):
                continue
            new_path = path + [nxt]
            if nxt == goal_id:
                return new_path
            queue.append(new_path)
    return None


class RouteChoiceRequired(Exception):
    """Navy round-trip (A -> M -> A) requires the player to pick the intermediate sea tile."""

    def __init__(self, unit: Unit, destination: str, options: list[dict]):
        super().__init__(f"Choose route for {unit.id} ({unit.tile_id} -> {destination}).")
        self.info = {
            "tile_id": unit.tile_id,
            "to_tile_id": destination,
            "unit_id": unit.id,
            "options": options,
            "paths": [list(opt["path"]) for opt in options],
        }


class PinChoiceRequired(Exception):
    """The order can be replayed on fresh copies after the player chooses."""

    def __init__(
        self,
        unit: Unit,
        destination: str,
        must_leave: int,
        splits: list[dict],
        path: list[str] | None = None,
    ):
        super().__init__(f"Choose troops to leave on {unit.tile_id}.")
        self.info = {
            "tile_id": unit.tile_id, "to_tile_id": destination,
            "unit_id": unit.id, "strength": dict(unit.strength),
            "must_leave": must_leave,
            "previous_choices": {s["tile_id"]: s["left_strength"] for s in splits},
        }
        if path is not None:
            self.info["path"] = list(path)


def navy_round_trip_paths(
    country_id: str,
    start_tile_id: str,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    scenario_id: str = "",
) -> list[list[str]]:
    """Return all legal 2-step navy round-trip paths [A, M, A] from sea tile A."""
    start_tile = tiles.get(start_tile_id)
    if start_tile is None or not start_tile.is_sea or start_tile.is_impassable:
        return []
    paths: list[list[str]] = []
    for mid in sorted(start_tile.neighbor_ids):
        if mid == start_tile_id:
            continue
        mid_tile = tiles.get(mid)
        if mid_tile is None or not mid_tile.is_sea or mid_tile.is_impassable:
            continue
        if (
            can_cross_sea_passage(start_tile_id, mid, country_id, countries, tiles, scenario_id)
            and can_cross_sea_passage(mid, start_tile_id, country_id, countries, tiles, scenario_id)
        ):
            paths.append([start_tile_id, mid, start_tile_id])
    return paths


def _execute_step_by_step(
    unit_key: tuple[str, str],
    path: list[str],
    countries: dict[str, Country],
    tiles: Mapping[str, Tile],
    units: dict[tuple[str, str], Unit],
    leave_strength_req: Mapping[str, int] | None,
    *,
    leave_by_tile: Mapping[str, Mapping[str, int]] | None = None,
    pact_active: bool = False,
) -> tuple[str, list[dict]]:
    country_id, unit_id = unit_key
    splits: list[dict] = []

    for idx in range(len(path) - 1):
        unit = units[unit_key]
        curr_tile = tiles[unit.tile_id]
        next_id = path[idx + 1]

        must_leave = _required_pinned_troops(
            unit,
            country_id,
            curr_tile,
            units,
            pact_active=pact_active,
            next_tile=tiles.get(next_id),
            countries=countries,
        )
        total = _unit_total_strength(unit)
        if must_leave >= total:
            if idx > 0:
                # The command already moved before being stopped in transit.
                units[unit_key] = replace(unit, used=True)
            return "pinned_stopped", splits

        if must_leave > 0:
            if available_command_tokens(country_id, unit.unit_type, units) <= 0:
                if idx > 0:
                    units[unit_key] = replace(unit, used=True)
                    return "pinned_stopped", splits
                return "cancelled_no_command_token", splits
            requested = leave_strength_req if idx == 0 else None
            if leave_by_tile is not None:
                requested = leave_by_tile.get(unit.tile_id, requested)
                if requested is None and sum(n > 0 for n in unit.strength.values()) > 1:
                    raise PinChoiceRequired(unit, path[-1], must_leave, splits, path=path)
                if requested is not None and (
                    not isinstance(requested, Mapping)
                    or any(type(n) is not int or not 0 <= n <= unit.strength.get(k, 0)
                           for k, n in requested.items())
                    or sum(requested.values()) != must_leave
                ):
                    raise ValueError(f"Invalid leave strength on {unit.tile_id}.")
            leave = _choose_leave_strength(unit, must_leave, requested)
            new_id = _next_unit_id(countries[country_id])
            left_unit = Unit(
                id=new_id,
                tile_id=unit.tile_id,
                unit_type=unit.unit_type,
                strength=leave,
                used=True,
            )
            units[(country_id, new_id)] = left_unit
            country = countries[country_id]
            countries[country_id] = replace(country, unit_ids=[*country.unit_ids, new_id])

            rem_strength = {
                k: v - leave.get(k, 0) for k, v in unit.strength.items() if v - leave.get(k, 0) > 0
            }
            units[unit_key] = replace(unit, strength=rem_strength)
            splits.append({
                "tile_id": unit.tile_id,
                "new_unit_id": new_id,
                "left_strength": leave,
            })

        units[unit_key] = replace(units[unit_key], tile_id=next_id)

    units[unit_key] = replace(units[unit_key], used=True)
    return "moved", splits


def find_movement_route(
    country_id: str,
    unit: Unit,
    to_tile_id: str,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    units: Mapping[tuple[str, str], Unit],
    railways: Mapping[str, tuple[str, ...]],
    *,
    pact_active: bool = False,
    scenario_id: str = "",
    explicit_path=None,
) -> tuple[list[str] | None, str]:
    """Check the requested route without executing a move."""
    if to_tile_id not in tiles:
        return None, "invalid"
    start_tile = tiles[unit.tile_id]
    dest_tile = tiles[to_tile_id]
    if dest_tile.is_impassable:
        return None, "invalid"
    if to_tile_id == unit.tile_id:
        if unit.unit_type == UnitType.AIR_FORCE:
            # Air units cannot be pinned; same-tile sortie marks the unit used in place.
            return [unit.tile_id, unit.tile_id], "step"
        if unit.unit_type == UnitType.NAVY:
            if not start_tile.is_sea:
                return None, "invalid"
            candidates = navy_round_trip_paths(
                country_id, unit.tile_id, countries, tiles, scenario_id
            )
            if explicit_path is not None:
                if (
                    isinstance(explicit_path, (list, tuple))
                    and len(explicit_path) == 3
                    and [str(t) for t in explicit_path] in candidates
                ):
                    return [str(t) for t in explicit_path], "step"
                return None, "invalid"
            return (candidates[0], "step") if candidates else (None, "invalid")
        return None, "invalid"
    if country_id == "CHN" and unit.unit_type == UnitType.ARMY and dest_tile.is_sea:
        return None, "invalid"

    if unit.unit_type == UnitType.ARMY and to_tile_id in allied_restrictions(
        countries, tiles, units
    )[0].get(country_id, ()):
        return None, "allied_restriction"
    start_owner = _tile_owner(start_tile.id, countries)
    if _pact_blocks_tile(country_id, start_owner, dest_tile, countries, pact_active):
        return None, "invalid"

    path: list[str] | None = None
    mode = "step"

    if unit.unit_type == UnitType.AIR_FORCE:
        path = _find_step_path(
            unit.tile_id,
            to_tile_id,
            2,
            tiles,
            lambda _s, _u, v: not _pact_blocks_tile(
                country_id, start_owner, v, countries, pact_active
            ),
            explicit_path,
        )
    elif unit.unit_type == UnitType.NAVY:
        if start_tile.is_sea and dest_tile.is_sea:
            path = _find_step_path(
                unit.tile_id,
                to_tile_id,
                2,
                tiles,
                lambda _s, u, v: (
                    v.is_sea
                    and can_cross_sea_passage(
                        u.id, v.id, country_id, countries, tiles, scenario_id
                    )
                ),
                explicit_path,
            )
    else:
        if not start_tile.is_sea and not dest_tile.is_sea:
            if to_tile_id in start_tile.neighbor_ids:
                path = [unit.tile_id, to_tile_id]
            else:
                path = find_usable_railway_path(
                    unit.tile_id,
                    to_tile_id,
                    country_id,
                    countries,
                    tiles,
                    units,
                    railways,
                    pact_active=pact_active,
                )
                mode = "rail"
        elif not start_tile.is_sea and dest_tile.is_sea:
            if country_id != "CHN":
                path = _find_step_path(
                    unit.tile_id,
                    to_tile_id,
                    2,
                    tiles,
                    lambda _s, u, v: (
                        v.is_sea
                        and can_cross_sea_passage(
                            u.id, v.id, country_id, countries, tiles, scenario_id
                        )
                    ),
                    explicit_path,
                )
        elif start_tile.is_sea and not dest_tile.is_sea:
            if to_tile_id in start_tile.neighbor_ids:
                path = [unit.tile_id, to_tile_id]
        else:
            if country_id != "CHN":
                path = _find_step_path(
                    unit.tile_id,
                    to_tile_id,
                    2,
                    tiles,
                    lambda _s, u, v: (
                        v.is_sea
                        and can_cross_sea_passage(
                            u.id, v.id, country_id, countries, tiles, scenario_id
                        )
                    ),
                    explicit_path,
                )

    return path, mode


def duplicate_order_indices(orders: list[dict]) -> set[int]:
    """Reserve each unit for its first written order, regardless of execution order."""
    seen = set()
    duplicates = set()
    for index, order in enumerate(orders):
        uid = str(order.get("unit_id", ""))
        if uid in seen:
            duplicates.add(index)
        seen.add(uid)
    return duplicates


def _execute_single_order(
    country_id: str,
    order: Mapping,
    updated_countries: dict[str, Country],
    tiles: Mapping[str, Tile],
    updated_units: dict[tuple[str, str], Unit],
    railways: Mapping[str, tuple[str, ...]],
    *,
    duplicate: bool,
    pact_active: bool = False,
    scenario_id: str = "",
    leave_strength_override: Mapping[str, int] | None = None,
    leave_by_tile: Mapping[str, Mapping[str, int]] | None = None,
    path_override: list[str] | None = None,
    require_route_choice: bool = False,
) -> dict:
    unit_id = str(order.get("unit_id", ""))
    to_tile_id = str(order.get("to_tile_id", ""))
    # Older saves can still contain duplicates. Keep their original log indices.
    if duplicate:
        return {"country_id": country_id, "unit_id": unit_id, "to_tile_id": to_tile_id,
                "status": "invalid", "reason": "同一支部队仅第一条指令有效。"}
    from_tile_id = order.get("from_tile_id")
    explicit_path = path_override if path_override is not None else order.get("path")
    leave_req = leave_strength_override if leave_strength_override is not None else order.get("leave_strength")
    unit_key = (country_id, unit_id)

    unit = updated_units.get(unit_key)
    if unit is None or unit.used or to_tile_id not in tiles:
        return {"country_id": country_id, "unit_id": unit_id, "to_tile_id": to_tile_id, "status": "invalid"}
    if to_tile_id == unit.tile_id and unit.unit_type not in (UnitType.AIR_FORCE, UnitType.NAVY):
        return {"country_id": country_id, "unit_id": unit_id, "to_tile_id": to_tile_id, "status": "invalid"}
    if from_tile_id is not None and str(from_tile_id) != unit.tile_id:
        return {"country_id": country_id, "unit_id": unit_id, "to_tile_id": to_tile_id, "status": "invalid"}

    start_tile = tiles[unit.tile_id]
    if (
        require_route_choice
        and unit.unit_type == UnitType.NAVY
        and to_tile_id == unit.tile_id
        and explicit_path is None
    ):
        candidates = navy_round_trip_paths(
            country_id, unit.tile_id, updated_countries, tiles, scenario_id
        )
        if not candidates:
            return {"country_id": country_id, "unit_id": unit_id, "to_tile_id": to_tile_id, "status": "invalid"}
        options: list[dict] = []
        for cand in candidates:
            mid = cand[1]
            enemy_ships = sum(
                _unit_total_strength(u)
                for (uc, _), u in updated_units.items()
                if u.tile_id == mid
                and u.unit_type == UnitType.NAVY
                and are_enemies(country_id, uc, pact_active=pact_active)
            )
            options.append({
                "path": list(cand),
                "mid_tile_id": mid,
                "enemy_ships": enemy_ships,
            })
        raise RouteChoiceRequired(unit, to_tile_id, options)

    path, mode = find_movement_route(
        country_id, unit, to_tile_id, updated_countries, tiles, updated_units, railways,
        pact_active=pact_active, scenario_id=scenario_id, explicit_path=explicit_path,
    )
    if path is None:
        entry = {"country_id": country_id, "unit_id": unit_id, "to_tile_id": to_tile_id, "status": "invalid"}
        if mode == "allied_restriction":
            entry["reason"] = mode
        return entry

    if mode == "rail":
        status, splits = _execute_step_by_step(
            unit_key,
            [start_tile.id, to_tile_id],
            updated_countries,
            tiles,
            updated_units,
            leave_req,
            leave_by_tile=leave_by_tile,
            pact_active=pact_active,
        )
        return {
            "country_id": country_id,
            "unit_id": unit_id,
            "from_tile_id": start_tile.id,
            "to_tile_id": updated_units[unit_key].tile_id,
            "mode": "rail",
            "path": path,
            "status": status,
            "splits": splits,
        }

    status, splits = _execute_step_by_step(
        unit_key,
        path,
        updated_countries,
        tiles,
        updated_units,
        leave_req,
        leave_by_tile=leave_by_tile,
        pact_active=pact_active,
    )
    return {
        "country_id": country_id,
        "unit_id": unit_id,
        "from_tile_id": start_tile.id,
        "to_tile_id": updated_units[unit_key].tile_id,
        "mode": "step",
        "path": path,
        "status": status,
        "splits": splits,
    }


def resolve_movement(
    round_state: RoundState,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    units: Mapping[tuple[str, str], Unit],
    railways: Mapping[str, tuple[str, ...]],
    turn_order: tuple[str | None, ...],
    planning_orders: Mapping[str, list[dict]],
    player_id: str,
    *,
    expected_round: int,
    pact_active: bool = False,
    scenario_id: str = "",
) -> MovementResult:
    """Execute Phase 3 movement in turn-order sequence, then advance to COMBAT."""
    next_round_state = round_state.advance(
        player_id, expected_round=expected_round, expected_phase=Phase.MOVEMENT
    )

    updated_countries = {cid: replace(c, unit_ids=list(c.unit_ids)) for cid, c in countries.items()}
    updated_units = {
        k: replace(u, strength=dict(u.strength), used=False) for k, u in units.items()
    }
    log: list[dict] = []
    tiles = dict(tiles)
    defense = []

    for country_id in turn_order:
        if country_id is None or country_id not in updated_countries:
            continue
        orders = planning_orders.get(country_id, [])
        duplicates = duplicate_order_indices(orders)
        for order_index, order in enumerate(orders):
            log.append(
                _execute_single_order(
                    country_id,
                    order,
                    updated_countries,
                    tiles,
                    updated_units,
                    railways,
                    duplicate=order_index in duplicates,
                    pact_active=pact_active,
                    scenario_id=scenario_id,
                )
            )
            log[-1]["order_index"] = order_index

            defense.extend(apply_neutral_entry(
                log[-1], updated_countries, tiles, updated_units, turn_order, pact_active=pact_active
            ))

    updated_tiles = (
        dict(tiles)
        if pending_carrier_fleets(updated_units)
        else update_conflict_markers(tiles, updated_units, updated_countries, pact_active=pact_active)
    )
    if not pending_carrier_fleets(updated_units):
        next_round_state = next_round_state.advance(
            player_id,
            expected_round=next_round_state.round_number,
            expected_phase=Phase.CARRIER_AIRCRAFT,
        )
    return MovementResult(next_round_state, updated_countries, updated_units, updated_tiles, tuple(log), tuple(defense))


def pending_carrier_fleets(
    units: Mapping[tuple[str, str], Unit],
) -> tuple[tuple[str, str], ...]:
    return tuple(
        sorted(
            key
            for key, unit in units.items()
            if unit.unit_type == UnitType.NAVY and unit.strength.get("CV", 0) > 0
        )
    )


def dispatch_carrier_aircraft(
    round_state: RoundState,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    units: Mapping[tuple[str, str], Unit],
    pending_fleets: tuple[tuple[str, str], ...],
    country_id: str,
    fleet_unit_id: str,
    to_tile_id: str,
    player_id: str,
    *,
    pact_active: bool = False,
) -> tuple[RoundState, dict[str, Country], dict[str, Tile], dict[tuple[str, str], Unit], tuple[tuple[str, str], ...]]:
    if round_state.phase != Phase.CARRIER_AIRCRAFT:
        raise ValueError("Carrier aircraft can only be dispatched during the CARRIER_AIRCRAFT phase.")
    fleet_key = (country_id, fleet_unit_id)
    if fleet_key not in pending_fleets:
        raise ValueError(f"Fleet {country_id}/{fleet_unit_id} has no available carrier aircraft.")
    fleet = units.get(fleet_key)
    if fleet is None or fleet.tile_id not in tiles:
        raise ValueError("Carrier fleet not found.")
    if to_tile_id not in tiles:
        raise ValueError(f"Unknown destination tile {to_tile_id!r}.")
    if tiles[to_tile_id].is_impassable:
        raise ValueError("Carrier aircraft cannot be dispatched to an impassable tile.")
    if to_tile_id != fleet.tile_id and to_tile_id not in tiles[fleet.tile_id].neighbor_ids:
        raise ValueError("Carrier aircraft can only be dispatched to the fleet's tile or an adjacent tile.")

    cv_count = fleet.strength.get("CV", 0)
    if cv_count <= 0:
        raise ValueError("Fleet contains no CV.")

    updated_countries = {cid: replace(c, unit_ids=list(c.unit_ids)) for cid, c in countries.items()}
    updated_units = {k: replace(u, strength=dict(u.strength)) for k, u in units.items()}

    new_id = _next_unit_id(updated_countries[country_id])
    carrier_air = Unit(
        id=new_id,
        tile_id=to_tile_id,
        unit_type=UnitType.AIR_FORCE,
        strength={"ftr": cv_count},
        used=True,
        is_carrier_air=True,
    )
    updated_units[(country_id, new_id)] = carrier_air
    country = updated_countries[country_id]
    updated_countries[country_id] = replace(country, unit_ids=[*country.unit_ids, new_id])

    remaining = tuple(k for k in pending_fleets if k != fleet_key)
    # Keep even the final dispatch reversible until the players confirm.
    return round_state, updated_countries, dict(tiles), updated_units, remaining


def finish_carrier_phase(
    round_state: RoundState,
    tiles: Mapping[str, Tile],
    units: Mapping[tuple[str, str], Unit],
    player_id: str,
    countries: Mapping[str, Country] | None = None,
    *,
    pact_active: bool = False,
) -> tuple[RoundState, dict[str, Tile]]:
    if round_state.phase != Phase.CARRIER_AIRCRAFT:
        raise ValueError("Not in the CARRIER_AIRCRAFT phase.")
    next_round_state = round_state.advance(
        player_id,
        expected_round=round_state.round_number,
        expected_phase=Phase.CARRIER_AIRCRAFT,
    )
    next_tiles = update_conflict_markers(tiles, units, countries, pact_active=pact_active)
    return next_round_state, next_tiles


def next_active_movement_index(
    turn_order: tuple[str | None, ...],
    order_states: Mapping[str, tuple[str, ...]],
    start_index: int = 0,
) -> int:
    idx = max(0, start_index)
    while idx < len(turn_order):
        cid = turn_order[idx]
        if cid is not None and "pending" in order_states.get(cid, ()):
            return idx
        idx += 1
    return len(turn_order)


def execute_movement_order(
    round_state: RoundState,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    units: Mapping[tuple[str, str], Unit],
    railways: Mapping[str, tuple[str, ...]],
    turn_order: tuple[str | None, ...],
    planning_orders: Mapping[str, list[dict]],
    order_states: Mapping[str, tuple[str, ...]],
    turn_index: int,
    country_id: str,
    order_index: int,
    player_id: str,
    *,
    pact_active: bool = False,
    scenario_id: str = "",
    leave_strength: Mapping[str, int] | None = None,
    leave_by_tile: Mapping[str, Mapping[str, int]] | None = None,
    path: list[str] | None = None,
) -> tuple[RoundState, dict[str, Country], dict[tuple[str, str], Unit], dict[str, tuple[str, ...]], int, dict]:
    if round_state.phase != Phase.MOVEMENT:
        raise ValueError("Movement orders can only be executed during the MOVEMENT phase.")
    if not (0 <= turn_index < len(turn_order)) or turn_order[turn_index] != country_id:
        raise ValueError(f"It is not {country_id}'s turn to execute movement.")
    states = list(order_states.get(country_id, ()))
    orders = planning_orders.get(country_id, [])
    if not (0 <= order_index < len(orders)) or order_index >= len(states):
        raise ValueError("Movement order index out of range.")
    if states[order_index] != "pending":
        raise ValueError("Movement order has already been resolved.")

    updated_countries = {cid: replace(c, unit_ids=list(c.unit_ids)) for cid, c in countries.items()}
    updated_units = {k: replace(u, strength=dict(u.strength)) for k, u in units.items()}
    entry = _execute_single_order(
        country_id,
        orders[order_index],
        updated_countries,
        tiles,
        updated_units,
        railways,
        duplicate=order_index in duplicate_order_indices(orders),
        pact_active=pact_active,
        scenario_id=scenario_id,
        leave_strength_override=leave_strength,
        leave_by_tile=leave_by_tile if leave_by_tile is not None else {},
        path_override=path,
        require_route_choice=True,
    )
    entry["order_index"] = order_index
    actually_moved = entry["status"] == "moved" or (
        entry["status"] == "pinned_stopped" and entry.get("to_tile_id") != entry.get("from_tile_id")
    )
    states[order_index] = "moved" if actually_moved else "invalid"

    new_order_states = dict(order_states)
    new_order_states[country_id] = tuple(states)
    next_index = next_active_movement_index(turn_order, new_order_states, turn_index)
    next_round_state = round_state
    if next_index >= len(turn_order):
        next_round_state = round_state.advance(
            player_id, expected_round=round_state.round_number, expected_phase=Phase.MOVEMENT
        )
    return next_round_state, updated_countries, updated_units, new_order_states, next_index, entry


def skip_movement_order(
    round_state: RoundState,
    turn_order: tuple[str | None, ...],
    order_states: Mapping[str, tuple[str, ...]],
    turn_index: int,
    country_id: str,
    order_index: int,
    player_id: str,
) -> tuple[RoundState, dict[str, tuple[str, ...]], int, dict]:
    if round_state.phase != Phase.MOVEMENT:
        raise ValueError("Movement orders can only be skipped during the MOVEMENT phase.")
    if not (0 <= turn_index < len(turn_order)) or turn_order[turn_index] != country_id:
        raise ValueError(f"It is not {country_id}'s turn to execute movement.")
    states = list(order_states.get(country_id, ()))
    if not (0 <= order_index < len(states)):
        raise ValueError("Movement order index out of range.")
    if states[order_index] != "pending":
        raise ValueError("Movement order has already been resolved.")

    states[order_index] = "skipped"
    new_order_states = dict(order_states)
    new_order_states[country_id] = tuple(states)
    next_index = next_active_movement_index(turn_order, new_order_states, turn_index)
    next_round_state = round_state
    if next_index >= len(turn_order):
        next_round_state = round_state.advance(
            player_id, expected_round=round_state.round_number, expected_phase=Phase.MOVEMENT
        )
    entry = {
        "country_id": country_id,
        "order_index": order_index,
        "status": "skipped",
    }
    return next_round_state, new_order_states, next_index, entry


def _nearest_opposing_country(
    start_tile_id: str,
    invader_id: str,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    units: Mapping[tuple[str, str], Unit],
    turn_order: tuple[str | None, ...],
) -> str | None:
    opposing = [
        cid for cid in turn_order if cid is not None and cid in countries and are_enemies(invader_id, cid)
    ]
    for cid in countries:
        if cid not in opposing and are_enemies(invader_id, cid):
            opposing.append(cid)
    if not opposing:
        return None
    rank = {cid: idx for idx, cid in enumerate(opposing)}
    army_tiles: dict[str, list[str]] = {}
    for (uc, _), u in units.items():
        if uc in rank and u.unit_type == UnitType.ARMY and _unit_total_strength(u) > 0:
            army_tiles.setdefault(u.tile_id, []).append(uc)

    visited = {start_tile_id}
    queue: deque[tuple[str, int]] = deque([(start_tile_id, 0)])
    best_dist: int | None = None
    candidates: list[str] = []
    while queue:
        curr, dist = queue.popleft()
        if best_dist is not None and dist > best_dist:
            break
        for uc in army_tiles.get(curr, ()):
            best_dist = dist
            candidates.append(uc)
        for nxt in tiles[curr].neighbor_ids:
            if nxt in tiles and nxt not in visited and not tiles[nxt].is_impassable:
                visited.add(nxt)
                queue.append((nxt, dist + 1))
    if candidates:
        return min(candidates, key=lambda c: rank.get(c, 999))
    return opposing[0]


def neutral_candidates(entry, countries, tiles, units, turn_order, *, pact_active=False):
    if entry.get("status") not in ("moved", "pinned_stopped"):
        return []
    tile_id = entry.get("to_tile_id")
    invader_id = entry["country_id"]
    unit = units.get((invader_id, entry["unit_id"]))
    tile = tiles.get(tile_id)
    if (not unit or unit.unit_type != UnitType.ARMY or not tile or tile.is_sea
            or tile.is_impassable or tile.neutral_invaded or tile_id == entry.get("from_tile_id")
            or _tile_owner(tile_id, countries) is not None
            or (tile.pro_allied and invader_id in ALLIED_COUNTRIES)):
        return []
    opponents = {cid: c for cid, c in countries.items()
                 if are_enemies(invader_id, cid, pact_active=pact_active)}
    nearest = _nearest_opposing_country(tile_id, invader_id, opponents, tiles, units, turn_order)
    if nearest is None:
        return []
    return [nearest, *(cid for cid in opponents if cid != nearest)]


def apply_neutral_entry(entry, countries, tiles, units, turn_order, *, defender=None, pact_active=False):
    choices = neutral_candidates(entry, countries, tiles, units, turn_order, pact_active=pact_active)
    if defender is not None and defender not in choices:
        raise ValueError("无效的中立国指挥国家。")
    if not choices:
        return []
    defender_cid = defender or choices[0]
    tile_id = entry["to_tile_id"]
    tile = tiles[tile_id]
    invader = entry["country_id"]
    countries[invader] = replace(countries[invader], stress=countries[invader].stress + 1)
    entry.update(neutral_defender=defender_cid, invasion_stress=1)

    tiles[tile_id] = replace(tile, neutral_invaded=True, in_conflict=True, conflict_flipped=False)
    def_country = countries[defender_cid]
    new_tile_ids = list(def_country.tile_ids)
    if tile_id not in new_tile_ids:
        new_tile_ids.append(tile_id)

    spawned_keys: list[tuple[str, str]] = []
    new_unit_ids = list(def_country.unit_ids)
    countries[defender_cid] = replace(def_country, tile_ids=new_tile_ids, unit_ids=new_unit_ids)

    land_garrison = {
        k: int(v)
        for k, v in tile.neutral_garrison.items()
        if k in ("inf", "art", "arm") and int(v) > 0
    }
    air_garrison = {
        k: int(v)
        for k, v in tile.neutral_garrison.items()
        if k in ("ftr", "bmr") and int(v) > 0
    }
    if land_garrison:
        uid = _next_unit_id(countries[defender_cid])
        units[(defender_cid, uid)] = Unit(
            id=uid, tile_id=tile_id, unit_type=UnitType.ARMY, strength=land_garrison, used=False
        )
        new_unit_ids.append(uid)
        countries[defender_cid] = replace(countries[defender_cid], unit_ids=list(new_unit_ids))
        spawned_keys.append((defender_cid, uid))
    if air_garrison:
        uid = _next_unit_id(countries[defender_cid])
        units[(defender_cid, uid)] = Unit(
            id=uid, tile_id=tile_id, unit_type=UnitType.AIR_FORCE, strength=air_garrison, used=False
        )
        new_unit_ids.append(uid)
        countries[defender_cid] = replace(countries[defender_cid], unit_ids=list(new_unit_ids))
        spawned_keys.append((defender_cid, uid))

    return spawned_keys
