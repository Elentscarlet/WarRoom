from collections import deque
from collections.abc import Mapping
from dataclasses import replace

from .models import (
    Country,
    Tile,
    Unit,
    UnitType,
    UNIT_TYPE_LABELS_ZH,
    available_command_tokens,
    command_token_limit,
)
from .movement import (
    allied_restrictions,
    are_enemies,
    update_conflict_markers,
    _has_enemy_units_on_tile,
    _next_unit_id,
    _unit_total_strength,
)
from .phases import Phase, RoundState

MAX_UNIT_SIZE = 8
_AXIS_COUNTRIES = frozenset({"GER", "ITA", "JPN"})


def _is_ally_or_self(country_a: str, country_b: str) -> bool:
    return (country_a in _AXIS_COUNTRIES) == (country_b in _AXIS_COUNTRIES)


def _tile_owner(tile_id: str, countries: Mapping[str, Country]) -> str | None:
    for cid, country in countries.items():
        if tile_id in country.tile_ids:
            return cid
    return None


def valid_air_landing_tiles(
    unit: Unit,
    country_id: str,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    units: Mapping[tuple[str, str], Unit],
    *,
    pact_active: bool = False,
) -> list[str]:
    if unit.unit_type != UnitType.AIR_FORCE or _unit_total_strength(unit) <= 0:
        return []
    start = unit.tile_id
    if start not in tiles:
        return []

    visited = {start: 0}
    queue: deque[tuple[str, int]] = deque([(start, 0)])
    reachable: list[str] = []
    while queue:
        curr, dist = queue.popleft()
        reachable.append(curr)
        if dist >= 2:
            continue
        for nxt in tiles[curr].neighbor_ids:
            if nxt in tiles and nxt not in visited:
                visited[nxt] = dist + 1
                queue.append((nxt, dist + 1))

    valid: list[str] = []
    forbidden = allied_restrictions(countries, tiles, units)[1].get(country_id, ())
    for tid in reachable:
        if tid in forbidden:
            continue
        tile = tiles[tid]
        if tile.is_impassable:
            continue
        if not tile.is_sea:
            owner = _tile_owner(tid, countries)
            if owner is not None:
                # Friendly control permits landing even while enemy forces contest the land.
                if _is_ally_or_self(country_id, owner):
                    valid.append(tid)
                continue
        has_blocking_enemy = any(
            u.tile_id == tid
            and are_enemies(country_id, uc, pact_active=pact_active)
            and _unit_total_strength(u) > 0
            and not (u.unit_type == UnitType.AIR_FORCE and u.used)
            for (uc, _), u in units.items()
        )
        if tile.in_conflict or has_blocking_enemy:
            continue
        if not tile.is_sea:
            if tile.pro_allied and country_id not in _AXIS_COUNTRIES:
                valid.append(tid)
        elif unit.is_carrier_air:
            has_friendly_cv = any(
                u.tile_id == tid
                and _is_ally_or_self(country_id, uc)
                and u.unit_type == UnitType.NAVY
                and int(u.strength.get("CV", 0)) > 0
                for (uc, _), u in units.items()
            )
            if has_friendly_cv:
                valid.append(tid)
    return valid


def eliminate_stranded_air_units(
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    units: Mapping[tuple[str, str], Unit],
    *,
    pact_active: bool = False,
) -> tuple[dict[str, Country], dict[tuple[str, str], Unit]]:
    next_units = dict(units)
    removed_by_country: dict[str, set[str]] = {}
    # Pass 1: return all temporary carrier air tokens first so they don't block landing checks.
    for (cid, uid), unit in list(next_units.items()):
        if unit.is_carrier_air:
            next_units.pop((cid, uid), None)
            removed_by_country.setdefault(cid, set()).add(uid)

    refreshed_tiles = update_conflict_markers(
        tiles, next_units, countries, pact_active=pact_active, ignore_used_air=True
    )

    # Pass 2: eliminate land-based air units that have no valid landing tile within 2 steps.
    for (cid, uid), unit in list(next_units.items()):
        if unit.unit_type == UnitType.AIR_FORCE and unit.used and _unit_total_strength(unit) > 0:
            if not valid_air_landing_tiles(
                unit, cid, countries, refreshed_tiles, next_units, pact_active=pact_active
            ):
                next_units.pop((cid, uid), None)
                removed_by_country.setdefault(cid, set()).add(uid)

    next_countries = dict(countries)
    for cid, removed_ids in removed_by_country.items():
        country = next_countries.get(cid)
        if country is not None:
            next_countries[cid] = replace(
                country,
                unit_ids=[u for u in country.unit_ids if u not in removed_ids],
            )
    return next_countries, next_units


def land_air_unit(
    round_state: RoundState,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    units: Mapping[tuple[str, str], Unit],
    country_id: str,
    unit_id: str,
    to_tile_id: str,
    *,
    pact_active: bool = False,
) -> dict[tuple[str, str], Unit]:
    if round_state.phase != Phase.REFIT_DEPLOY:
        raise ValueError("Air landing is only allowed during REFIT_DEPLOY.")
    key = (country_id, unit_id)
    unit = units.get(key)
    if unit is None or unit.unit_type != UnitType.AIR_FORCE:
        raise ValueError("Target unit is not an air force unit.")
    if not unit.used:
        raise ValueError("This air unit does not require landing.")
    allowed = valid_air_landing_tiles(
        unit, country_id, countries, tiles, units, pact_active=pact_active
    )
    if to_tile_id not in allowed:
        raise ValueError(f"Tile {to_tile_id!r} is not a valid landing zone.")

    next_units = dict(units)
    next_units[key] = replace(unit, tile_id=to_tile_id, used=False)
    return next_units


def merge_units(
    round_state: RoundState,
    countries: Mapping[str, Country],
    units: Mapping[tuple[str, str], Unit],
    country_id: str,
    source_unit_id: str,
    target_unit_id: str,
) -> tuple[dict[str, Country], dict[tuple[str, str], Unit]]:
    if round_state.phase not in (Phase.PLANNING, Phase.REFIT_DEPLOY):
        raise ValueError("Unit reorganization is only allowed during PLANNING or REFIT_DEPLOY.")
    if source_unit_id == target_unit_id:
        raise ValueError("Cannot merge a unit with itself.")
    src = units.get((country_id, source_unit_id))
    dst = units.get((country_id, target_unit_id))
    if src is None or dst is None:
        raise ValueError("Source or target unit not found.")
    if src.tile_id != dst.tile_id or src.unit_type != dst.unit_type:
        raise ValueError("Units must be on the same tile and of the same type to merge.")

    combined_total = _unit_total_strength(src) + _unit_total_strength(dst)
    if combined_total > MAX_UNIT_SIZE:
        raise ValueError(f"Merged unit exceeds max size of {MAX_UNIT_SIZE}.")

    merged_strength = dict(dst.strength)
    for troop, cnt in src.strength.items():
        if cnt > 0:
            merged_strength[troop] = merged_strength.get(troop, 0) + cnt

    next_units = dict(units)
    next_units[(country_id, target_unit_id)] = replace(
        dst,
        strength=merged_strength,
        used=dst.used or src.used,
    )
    next_units.pop((country_id, source_unit_id), None)

    next_countries = dict(countries)
    country = next_countries[country_id]
    next_countries[country_id] = replace(
        country,
        unit_ids=[u for u in country.unit_ids if u != source_unit_id],
    )
    return next_countries, next_units


def split_unit(
    round_state: RoundState,
    countries: Mapping[str, Country],
    units: Mapping[tuple[str, str], Unit],
    country_id: str,
    source_unit_id: str,
    split_strength: Mapping[str, int],
) -> tuple[dict[str, Country], dict[tuple[str, str], Unit]]:
    if round_state.phase not in (Phase.PLANNING, Phase.REFIT_DEPLOY):
        raise ValueError("Unit reorganization is only allowed during PLANNING or REFIT_DEPLOY.")
    src = units.get((country_id, source_unit_id))
    if src is None:
        raise ValueError("Source unit not found.")

    cleaned_split: dict[str, int] = {}
    for troop, raw_cnt in split_strength.items():
        cnt = int(raw_cnt)
        if cnt < 0 or cnt > src.strength.get(troop, 0):
            raise ValueError(f"Invalid split count for {troop!r}.")
        if cnt > 0:
            cleaned_split[troop] = cnt

    split_total = sum(cleaned_split.values())
    src_total = _unit_total_strength(src)
    rem_total = src_total - split_total
    if split_total <= 0 or rem_total <= 0:
        raise ValueError("Both resulting units must have at least 1 troop.")
    if split_total > MAX_UNIT_SIZE or rem_total > MAX_UNIT_SIZE:
        raise ValueError(f"Unit size cannot exceed {MAX_UNIT_SIZE}.")

    rem_strength = {
        troop: cnt - cleaned_split.get(troop, 0)
        for troop, cnt in src.strength.items()
        if cnt - cleaned_split.get(troop, 0) > 0
    }
    country = countries[country_id]
    if not src.is_carrier_air and available_command_tokens(country_id, src.unit_type, units) <= 0:
        lim = command_token_limit(country_id, src.unit_type)
        lbl = UNIT_TYPE_LABELS_ZH.get(src.unit_type, src.unit_type.value)
        raise ValueError(f"{country_id} {lbl}指挥兵牌已达上限（{lim}/{lim}），无法拆分；请先合并同类部队腾出兵牌。")
    new_id = _next_unit_id(country)
    new_unit = Unit(
        id=new_id,
        tile_id=src.tile_id,
        unit_type=src.unit_type,
        strength=cleaned_split,
        used=src.used,
        is_carrier_air=src.is_carrier_air,
    )

    next_units = dict(units)
    next_units[(country_id, source_unit_id)] = replace(src, strength=rem_strength)
    next_units[(country_id, new_id)] = new_unit

    next_countries = dict(countries)
    next_countries[country_id] = replace(country, unit_ids=[*country.unit_ids, new_id])
    return next_countries, next_units


def finish_refit_phase(
    round_state: RoundState,
    units: Mapping[tuple[str, str], Unit],
    player_id: str,
) -> tuple[RoundState, dict[tuple[str, str], Unit]]:
    if round_state.phase != Phase.REFIT_DEPLOY:
        raise ValueError("Not in REFIT_DEPLOY phase.")
    for unit in units.values():
        if unit.unit_type == UnitType.AIR_FORCE and unit.used and _unit_total_strength(unit) > 0:
            raise ValueError("All moved or battle-tested air units must land first.")

    next_units = {
        k: replace(u, used=False)
        for k, u in units.items()
    }
    next_round = round_state.advance(
        player_id,
        expected_round=round_state.round_number,
        expected_phase=Phase.REFIT_DEPLOY,
    )
    return next_round, next_units


def _unit_type_for_troop(troop: str) -> UnitType:
    if troop in ("inf", "art", "arm"):
        return UnitType.ARMY
    if troop in ("BB", "CV", "CR", "SS"):
        return UnitType.NAVY
    if troop in ("ftr", "bmr"):
        return UnitType.AIR_FORCE
    raise ValueError(f"Unknown troop type {troop!r}.")


def deployment_excess(tile: Tile | None, troops: Mapping[str, int]) -> int:
    """Only bombed industry reduces deployment slots (rulebook p. 20)."""
    if not tile or not tile.can_produce_units or not tile.bomb_tokens:
        return 0
    return max(0, sum(troops.values()) - tile.production_unit_limit)


def naval_deploy_sea_tiles(tile_id: str, tiles: Mapping[str, Tile]) -> list[str]:
    """Return port destinations enabled in this scenario, in configured order."""
    tile = tiles.get(tile_id)
    if tile is None:
        return []
    if tile.is_sea:
        return [tile_id]
    sea_ids: list[str] = []
    for port in tile.ports:
        sea = tiles.get(port.sea_tile)
        if sea is not None and sea.is_sea and port.sea_tile not in sea_ids:
            sea_ids.append(port.sea_tile)
    return sea_ids


def can_deploy_troop_now(
    country_id: str,
    tile_id: str,
    troop: str,
    units: Mapping[tuple[str, str], Unit],
    tiles: Mapping[str, Tile] | None = None,
) -> bool:
    """Return False when neither a free Command Token nor an existing <8 stack can accept troop."""
    branch = _unit_type_for_troop(troop)
    if available_command_tokens(country_id, branch, units) > 0:
        return True
    if branch == UnitType.NAVY and tiles is not None:
        valid_tiles = set(naval_deploy_sea_tiles(tile_id, tiles))
    else:
        valid_tiles = {tile_id}
    return any(
        owner == country_id
        and u.unit_type == branch
        and not u.is_carrier_air
        and u.tile_id in valid_tiles
        and 0 < _unit_total_strength(u) < MAX_UNIT_SIZE
        for (owner, _), u in units.items()
    )


def deploy_create_unit(
    round_state: RoundState,
    countries: Mapping[str, Country],
    units: Mapping[tuple[str, str], Unit],
    pending_deployments: Mapping[str, Mapping[str, Mapping[str, int]]],
    country_id: str,
    tile_id: str,
    deploy_strength: Mapping[str, int],
    *,
    tiles: Mapping[str, Tile] | None = None,
) -> tuple[dict[str, Country], dict[tuple[str, str], Unit], dict[str, dict[str, dict[str, int]]]]:
    if round_state.phase != Phase.REFIT_DEPLOY:
        raise ValueError("Deployment is only allowed during REFIT_DEPLOY phase.")
    country = countries.get(country_id)
    if country is None:
        raise ValueError(f"Unknown country {country_id!r}.")

    deps_c = {tid: dict(u_d) for tid, u_d in pending_deployments.get(country_id, {}).items()}
    tile_deps = dict(deps_c.get(tile_id, {}))
    if tiles and deployment_excess(tiles.get(tile_id), tile_deps):
        raise ValueError("请先选择因轰炸而超出产能的待部署单位并销毁。")

    cleaned: dict[str, int] = {}
    inferred_type: UnitType | None = None
    for troop, raw_cnt in deploy_strength.items():
        cnt = int(raw_cnt)
        if cnt <= 0:
            continue
        t_type = _unit_type_for_troop(troop)
        if inferred_type is None:
            inferred_type = t_type
        elif inferred_type != t_type:
            raise ValueError("All deployed troops in one unit must share the same unit type.")
        if tile_deps.get(troop, 0) < cnt:
            raise ValueError(f"Not enough pending {troop!r} on tile {tile_id!r}.")
        cleaned[troop] = cnt

    if inferred_type is None or sum(cleaned.values()) <= 0:
        raise ValueError("Deployment strength must be positive.")
    if sum(cleaned.values()) > MAX_UNIT_SIZE:
        raise ValueError(f"Deployed unit exceeds max size {MAX_UNIT_SIZE}.")
    if available_command_tokens(country_id, inferred_type, units) <= 0:
        lim = command_token_limit(country_id, inferred_type)
        lbl = UNIT_TYPE_LABELS_ZH.get(inferred_type, inferred_type.value)
        raise ValueError(
            f"{country_id} {lbl}指挥兵牌已达上限（{lim}/{lim}），无法新建部队；请先并入已有编队、合并部队腾出兵牌，或销毁无法部署的单位。"
        )

    for troop, cnt in cleaned.items():
        tile_deps[troop] -= cnt
        if tile_deps[troop] <= 0:
            tile_deps.pop(troop, None)
    if tile_deps:
        deps_c[tile_id] = tile_deps
    else:
        deps_c.pop(tile_id, None)

    spawn_tile_id = tile_id
    if inferred_type == UnitType.NAVY and tiles is not None:
        sea_tiles = naval_deploy_sea_tiles(tile_id, tiles)
        if not sea_tiles:
            raise ValueError(f"Naval deployment on {tile_id!r} requires an adjacent port sea region.")
        spawn_tile_id = sea_tiles[0]

    new_id = _next_unit_id(country)
    new_unit = Unit(
        id=new_id,
        tile_id=spawn_tile_id,
        unit_type=inferred_type,
        strength=cleaned,
        used=False,
    )
    next_units = dict(units)
    next_units[(country_id, new_id)] = new_unit
    next_countries = dict(countries)
    next_countries[country_id] = replace(country, unit_ids=[*country.unit_ids, new_id])
    next_deps = {
        cid: {tid: dict(u_d) for tid, u_d in t_map.items()}
        for cid, t_map in pending_deployments.items()
    }
    next_deps[country_id] = deps_c
    return next_countries, next_units, next_deps


def deploy_add_to_unit(
    round_state: RoundState,
    units: Mapping[tuple[str, str], Unit],
    pending_deployments: Mapping[str, Mapping[str, Mapping[str, int]]],
    country_id: str,
    tile_id: str,
    target_unit_id: str,
    deploy_strength: Mapping[str, int],
    *,
    tiles: Mapping[str, Tile] | None = None,
) -> tuple[dict[tuple[str, str], Unit], dict[str, dict[str, dict[str, int]]]]:
    if round_state.phase != Phase.REFIT_DEPLOY:
        raise ValueError("Deployment is only allowed during REFIT_DEPLOY phase.")
    dst = units.get((country_id, target_unit_id))
    if dst is None or dst.is_carrier_air or _unit_total_strength(dst) <= 0:
        raise ValueError("Target unit not found on deployment tile.")
    if dst.unit_type == UnitType.NAVY and tiles is not None:
        allowed_tiles = set(naval_deploy_sea_tiles(tile_id, tiles))
        if dst.tile_id not in allowed_tiles:
            raise ValueError("Target naval unit must be in the port's adjacent sea region.")
    elif dst.tile_id != tile_id:
        raise ValueError("Target unit not found on deployment tile.")

    deps_c = {tid: dict(u_d) for tid, u_d in pending_deployments.get(country_id, {}).items()}
    tile_deps = dict(deps_c.get(tile_id, {}))
    if tiles and deployment_excess(tiles.get(tile_id), tile_deps):
        raise ValueError("请先选择因轰炸而超出产能的待部署单位并销毁。")

    cleaned: dict[str, int] = {}
    for troop, raw_cnt in deploy_strength.items():
        cnt = int(raw_cnt)
        if cnt <= 0:
            continue
        if _unit_type_for_troop(troop) != dst.unit_type:
            raise ValueError("Deployed troop type does not match target unit.")
        if tile_deps.get(troop, 0) < cnt:
            raise ValueError(f"Not enough pending {troop!r} on tile {tile_id!r}.")
        cleaned[troop] = cnt

    add_total = sum(cleaned.values())
    if add_total <= 0:
        raise ValueError("Deployment strength must be positive.")
    if _unit_total_strength(dst) + add_total > MAX_UNIT_SIZE:
        raise ValueError(f"Unit size cannot exceed {MAX_UNIT_SIZE}.")

    new_str = dict(dst.strength)
    for troop, cnt in cleaned.items():
        new_str[troop] = new_str.get(troop, 0) + cnt
        tile_deps[troop] -= cnt
        if tile_deps[troop] <= 0:
            tile_deps.pop(troop, None)
    if tile_deps:
        deps_c[tile_id] = tile_deps
    else:
        deps_c.pop(tile_id, None)

    next_units = dict(units)
    next_units[(country_id, target_unit_id)] = replace(dst, strength=new_str)
    next_deps = {
        cid: {tid: dict(u_d) for tid, u_d in t_map.items()}
        for cid, t_map in pending_deployments.items()
    }
    next_deps[country_id] = deps_c
    return next_units, next_deps
