from collections.abc import Mapping
from dataclasses import replace

from .models import Country, CountryStatus, Resources, Tile, Unit
from .phases import Phase, RoundState

CASUALTY_POINTS: dict[str, int] = {
    "inf": 2,
    "art": 2,
    "arm": 4,
    "ftr": 4,
    "bmr": 6,
    "SS": 6,
    "CR": 10,
    "CV": 20,
    "BB": 20,
}

COUNTRY_PRESSURE_LIMITS: dict[str, int] = {
    "CHN": 4,
    "UK": 6,
    "SOV": 6,
    "USA": 5,
    "GER": 6,
    "ITA": 4,
    "JPN": 7,
}

STATUS_ORDER: tuple[CountryStatus, ...] = (
    CountryStatus.START,
    CountryStatus.LABOR_AND_CIVIL_UNREST,
    CountryStatus.DYSFUNCTIONAL_INFRASTRUCTURE,
    CountryStatus.SUPPLY_LINES_DISRUPTED,
    CountryStatus.ECONOMIC_COLLAPSE,
    CountryStatus.MASS_DESERTIONS,
)


def compute_casualty_points(casualties: Mapping[str, int]) -> int:
    return sum(
        CASUALTY_POINTS.get(troop, 0) * max(0, int(cnt))
        for troop, cnt in casualties.items()
    )


def stress_from_points(points: int) -> int:
    if points < 20:
        return 0
    if points < 36:
        return 1
    if points < 52:
        return 2
    if points < 70:
        return 3
    if points < 90:
        return 4
    return 5


def apply_morale_pressures(
    countries: Mapping[str, Country],
    round_casualties: Mapping[str, Mapping[str, int]],
    round_lost_tile_vp: Mapping[str, int],
    round_extra_stress: Mapping[str, int] | None = None,
) -> dict[str, Country]:
    next_countries: dict[str, Country] = {}
    extra = round_extra_stress or {}
    for cid, country in countries.items():
        pts = compute_casualty_points(round_casualties.get(cid, {}))
        gain = (
            stress_from_points(pts)
            + max(0, int(round_lost_tile_vp.get(cid, 0)))
            + max(0, int(extra.get(cid, 0)))
        )
        limit = COUNTRY_PRESSURE_LIMITS.get(cid, country.pressure_limit)
        next_countries[cid] = replace(
            country,
            stress=country.stress + gain,
            pressure_limit=limit,
        )
    return next_countries


def spend_medal_reduce_stress(
    round_state: RoundState,
    countries: Mapping[str, Country],
    country_id: str,
    count: int = 1,
) -> dict[str, Country]:
    if round_state.phase != Phase.MORALE:
        raise ValueError("Medals can only be spent during the MORALE phase.")
    country = countries.get(country_id)
    if country is None:
        raise ValueError(f"Unknown country {country_id!r}.")
    if count <= 0 or country.medals < count or country.stress < count:
        raise ValueError("Insufficient medals or stress to reduce.")
    next_countries = dict(countries)
    next_countries[country_id] = replace(
        country,
        medals=country.medals - count,
        stress=country.stress - count,
    )
    return next_countries


def spend_medals_reduce_status(
    round_state: RoundState,
    countries: Mapping[str, Country],
    country_id: str,
) -> dict[str, Country]:
    if round_state.phase != Phase.MORALE:
        raise ValueError("Medals can only be spent during the MORALE phase.")
    country = countries.get(country_id)
    if country is None:
        raise ValueError(f"Unknown country {country_id!r}.")
    limit = COUNTRY_PRESSURE_LIMITS.get(country_id, country.pressure_limit)
    status_idx = STATUS_ORDER.index(country.status)
    if status_idx <= 0:
        raise ValueError("Country is already at START status.")
    if limit <= 0 or country.medals < limit:
        raise ValueError("Insufficient medals to reduce status stage.")
    next_countries = dict(countries)
    next_countries[country_id] = replace(
        country,
        medals=country.medals - limit,
        status=STATUS_ORDER[status_idx - 1],
    )
    return next_countries


def resolve_morale(
    countries: Mapping[str, Country],
    units: Mapping[tuple[str, str], Unit] | None = None,
) -> dict[str, Country]:
    next_countries: dict[str, Country] = {}
    for cid, country in countries.items():
        limit = COUNTRY_PRESSURE_LIMITS.get(cid, country.pressure_limit)
        new_stress = country.stress
        status_idx = STATUS_ORDER.index(country.status)

        if limit > 0:
            while new_stress >= limit:
                if status_idx >= len(STATUS_ORDER) - 1:
                    break
                new_stress -= limit
                status_idx += 1

        if units is not None:
            has_units = any(
                uc == cid and sum(u.strength.values()) > 0
                for (uc, _), u in units.items()
            )
            if not has_units and status_idx < len(STATUS_ORDER) - 1:
                status_idx += 1

        next_countries[cid] = replace(
            country,
            stress=new_stress,
            status=STATUS_ORDER[status_idx],
            reached_red_zone=country.reached_red_zone or STATUS_ORDER[status_idx] in (
                CountryStatus.ECONOMIC_COLLAPSE, CountryStatus.MASS_DESERTIONS
            ),
            pressure_limit=limit,
        )
    return next_countries


def apply_status_penalties(
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    units: Mapping[tuple[str, str], Unit],
) -> tuple[dict[str, Country], dict[str, Tile], dict[str, int], dict[str, int]]:
    unrest_idx = STATUS_ORDER.index(CountryStatus.LABOR_AND_CIVIL_UNREST)
    infra_idx = STATUS_ORDER.index(CountryStatus.DYSFUNCTIONAL_INFRASTRUCTURE)
    supply_idx = STATUS_ORDER.index(CountryStatus.SUPPLY_LINES_DISRUPTED)

    next_countries: dict[str, Country] = {}
    pending_discard: dict[str, int] = {}
    pending_desertion: dict[str, int] = {}

    owner_by_tile: dict[str, str] = {}
    for cid, country in countries.items():
        s_idx = STATUS_ORDER.index(country.status)
        max_orders = (
            max(0, country.base_max_orders - 3)
            if s_idx >= supply_idx
            else country.base_max_orders
        )
        next_countries[cid] = replace(
            country,
            max_planning_orders=max_orders,
        )
        for tid in country.tile_ids:
            owner_by_tile[tid] = cid

        if s_idx >= unrest_idx and not country.is_collapsed:
            sp = country.stockpile
            total_sp = sp.oil + sp.iron + sp.osr
            if total_sp > 0:
                pending_discard[cid] = min(3, total_sp)
        if country.status == CountryStatus.MASS_DESERTIONS and not country.is_collapsed:
            if country.stress > 0:
                total_troops = sum(
                    sum(u.strength.values())
                    for (uc, _), u in units.items()
                    if uc == cid
                )
                if total_troops > 0:
                    pending_desertion[cid] = min(country.stress, total_troops)

    next_tiles: dict[str, Tile] = {}
    for tid, tile in tiles.items():
        if tile.is_sea:
            next_tiles[tid] = tile
            continue
        owner_cid = owner_by_tile.get(tid)
        infra_broken = False
        if owner_cid is not None and owner_cid in next_countries:
            infra_broken = STATUS_ORDER.index(next_countries[owner_cid].status) >= infra_idx
        is_bombed = tile.bomb_tokens > 0
        next_tiles[tid] = replace(
            tile,
            railway_usable=(not infra_broken) and (not is_bombed),
            port_usable=(not infra_broken) and (not is_bombed),
        )

    return next_countries, next_tiles, pending_discard, pending_desertion


def discard_morale_resources(
    round_state: RoundState,
    countries: Mapping[str, Country],
    pending_resource_discard: Mapping[str, int],
    country_id: str,
    payment: Mapping[str, int],
) -> tuple[dict[str, Country], dict[str, int]]:
    if round_state.phase != Phase.MORALE:
        raise ValueError("Resource discard is only allowed during MORALE phase.")
    need = int(pending_resource_discard.get(country_id, 0))
    if need <= 0:
        raise ValueError(f"{country_id} has no pending resource discard.")
    country = countries.get(country_id)
    if country is None:
        raise ValueError(f"Unknown country {country_id!r}.")
    d_oil = max(0, int(payment.get("oil", 0)))
    d_iron = max(0, int(payment.get("iron", 0)))
    d_osr = max(0, int(payment.get("osr", 0)))
    if d_oil + d_iron + d_osr != need:
        raise ValueError(f"Must discard exactly {need} resources.")
    sp = country.stockpile
    if d_oil > sp.oil or d_iron > sp.iron or d_osr > sp.osr:
        raise ValueError("Insufficient resources to discard.")

    next_countries = dict(countries)
    next_countries[country_id] = replace(
        country,
        stockpile=Resources(oil=sp.oil - d_oil, iron=sp.iron - d_iron, osr=sp.osr - d_osr),
    )
    next_pending = dict(pending_resource_discard)
    next_pending.pop(country_id, None)
    return next_countries, next_pending


def desert_morale_troop(
    round_state: RoundState,
    countries: Mapping[str, Country],
    units: Mapping[tuple[str, str], Unit],
    pending_desertions: Mapping[str, int],
    country_id: str,
    unit_id: str,
    troop: str,
    count: int = 1,
) -> tuple[dict[str, Country], dict[tuple[str, str], Unit], dict[str, int]]:
    if round_state.phase != Phase.MORALE:
        raise ValueError("Desertions are only allowed during MORALE phase.")
    need = int(pending_desertions.get(country_id, 0))
    if need < count or count <= 0:
        raise ValueError("Invalid desertion count.")
    key = (country_id, unit_id)
    unit = units.get(key)
    if unit is None or unit.strength.get(troop, 0) < count:
        raise ValueError("Target unit does not have enough troops to desert.")

    new_str = dict(unit.strength)
    new_str[troop] -= count
    if new_str[troop] <= 0:
        new_str.pop(troop, None)

    next_units = dict(units)
    next_countries = dict(countries)
    if sum(new_str.values()) > 0:
        next_units[key] = replace(unit, strength=new_str)
    else:
        next_units.pop(key, None)
        c = next_countries.get(country_id)
        if c is not None:
            next_countries[country_id] = replace(
                c, unit_ids=[u for u in c.unit_ids if u != unit_id]
            )

    next_pending = dict(pending_desertions)
    rem = need - count
    if rem > 0:
        next_pending[country_id] = rem
    else:
        next_pending.pop(country_id, None)
    return next_countries, next_units, next_pending


def check_collapsed_nations(
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    units: Mapping[tuple[str, str], Unit],
    turn_order: tuple[str | None, ...] = (),
) -> dict[str, Country]:
    from .movement import are_enemies

    next_countries = dict(countries)
    rank = {cid: idx for idx, cid in enumerate(turn_order) if cid is not None}

    for cid, country in list(next_countries.items()):
        has_units = any(
            uc == cid and sum(u.strength.values()) > 0
            for (uc, _), u in units.items()
        )
        if country.status == CountryStatus.MASS_DESERTIONS and not has_units:
            next_countries[cid] = replace(
                country,
                is_collapsed=True,
                stockpile=Resources(0, 0, 0),
                income=Resources(0, 0, 0),
            )

    # Allies occupying a collapsed nation's territory immediately claim it and gain medals.
    for cid, country in list(next_countries.items()):
        if not country.is_collapsed:
            continue
        remaining_tiles: list[str] = []
        for tid in country.tile_ids:
            occupying_allies = sorted(
                {
                    uc
                    for (uc, _), u in units.items()
                    if u.tile_id == tid
                    and sum(u.strength.values()) > 0
                    and uc != cid
                    and not are_enemies(cid, uc)
                    and not next_countries.get(uc, country).is_collapsed
                },
                key=lambda c: rank.get(c, 999),
            )
            if occupying_allies:
                claimer = occupying_allies[0]
                claimer_obj = next_countries[claimer]
                tile = tiles.get(tid)
                medal_gain = 3 if (tile is not None and tile.is_capital) else 1
                next_countries[claimer] = replace(
                    claimer_obj,
                    tile_ids=[*claimer_obj.tile_ids, tid],
                    medals=claimer_obj.medals + medal_gain,
                )
            else:
                remaining_tiles.append(tid)
        next_countries[cid] = replace(next_countries[cid], tile_ids=remaining_tiles)

    return next_countries


def check_victory(
    scenario_id: str,
    countries: Mapping[str, Country],
    units: Mapping[tuple[str, str], Unit],
    tiles: Mapping[str, Tile] | None = None,
) -> tuple[str | None, str]:
    from .movement import ALLIED_COUNTRIES, AXIS_COUNTRIES

    total_units = sum(sum(u.strength.values()) for u in units.values())
    if total_units == 0:
        return "draw", "All nations have no units remaining on the map."

    owner_by_tile: dict[str, str] = {}
    for cid, c in countries.items():
        for tid in c.tile_ids:
            if tiles is not None:
                tile = tiles.get(tid)
                if tile is not None and tile.in_conflict:
                    continue
            owner_by_tile[tid] = cid

    axis_wins = False
    allies_win = False

    if scenario_id == "eastern_front":
        axis_wins = (
            owner_by_tile.get("R1") in AXIS_COUNTRIES
            and owner_by_tile.get("G1") in AXIS_COUNTRIES
        )
        allies_win = (
            owner_by_tile.get("R1") in ALLIED_COUNTRIES
            and owner_by_tile.get("G1") in ALLIED_COUNTRIES
        )
    elif scenario_id == "war_in_europe":
        axis_caps = sum(1 for cap in ("B1", "R1", "U1") if owner_by_tile.get(cap) in AXIS_COUNTRIES)
        axis_wins = axis_caps >= 2
        allies_win = owner_by_tile.get("G1") in ALLIED_COUNTRIES
    elif scenario_id == "war_in_the_pacific":
        axis_wins = (
            (owner_by_tile.get("B24") in AXIS_COUNTRIES or owner_by_tile.get("B18") in AXIS_COUNTRIES)
            and (owner_by_tile.get("U4") in AXIS_COUNTRIES or owner_by_tile.get("U3") in AXIS_COUNTRIES)
        )
        allies_win = owner_by_tile.get("J1") in ALLIED_COUNTRIES
    else:
        axis_caps = sum(1 for cap in ("B1", "R1", "U1") if owner_by_tile.get(cap) in AXIS_COUNTRIES)
        axis_wins = axis_caps >= 2
        allies_win = (
            owner_by_tile.get("G1") in ALLIED_COUNTRIES
            and owner_by_tile.get("J1") in ALLIED_COUNTRIES
        )

    if axis_wins and allies_win:
        return None, ""
    if axis_wins:
        return "axis", "Axis achieved scenario capital victory."
    if allies_win:
        return "allies", "Allies achieved scenario capital victory."
    return None, ""
