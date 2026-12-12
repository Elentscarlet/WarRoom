from collections.abc import Mapping
from dataclasses import replace

from .models import Country, Resources, Tile, Unit, UnitType
from .movement import AXIS_COUNTRIES, are_enemies
from .phases import Phase, RoundState

UNIT_PRODUCTION_COSTS: dict[str, Resources] = {
    "inf": Resources(oil=0, iron=0, osr=2),
    "art": Resources(oil=0, iron=2, osr=1),
    "arm": Resources(oil=1, iron=1, osr=1),
    "ftr": Resources(oil=2, iron=1, osr=1),
    "bmr": Resources(oil=2, iron=2, osr=1),
    "SS": Resources(oil=1, iron=2, osr=1),
    "CR": Resources(oil=2, iron=3, osr=2),
    "CV": Resources(oil=4, iron=3, osr=3),
    "BB": Resources(oil=3, iron=4, osr=3),
}

RELIEF_TOTAL_COST = 5


def compute_production_cost(
    unit_counts: Mapping[str, int],
    relief_count: int,
    relief_payment: Mapping[str, int],
) -> tuple[Resources, dict[str, int]]:
    oil = 0
    iron = 0
    osr = 0
    cleaned_units: dict[str, int] = {}
    for troop, raw_cnt in unit_counts.items():
        if troop not in UNIT_PRODUCTION_COSTS:
            raise ValueError(f"Unknown producible unit {troop!r}.")
        cnt = int(raw_cnt)
        if cnt < 0:
            raise ValueError(f"Negative count for {troop!r}.")
        if cnt > 0:
            cleaned_units[troop] = cnt
            unit_cost = UNIT_PRODUCTION_COSTS[troop]
            oil += unit_cost.oil * cnt
            iron += unit_cost.iron * cnt
            osr += unit_cost.osr * cnt

    r_cnt = int(relief_count)
    if r_cnt < 0:
        raise ValueError("Relief count cannot be negative.")
    pay_oil = max(0, int(relief_payment.get("oil", 0)))
    pay_iron = max(0, int(relief_payment.get("iron", 0)))
    pay_osr = max(0, int(relief_payment.get("osr", 0)))
    if pay_oil + pay_iron + pay_osr != r_cnt * RELIEF_TOTAL_COST:
        raise ValueError(
            f"Relief payment must total {r_cnt * RELIEF_TOTAL_COST} resources."
        )

    total = Resources(oil=oil + pay_oil, iron=iron + pay_iron, osr=osr + pay_osr)
    return total, cleaned_units


def validate_production_order(
    country: Country,
    unit_counts: Mapping[str, int],
    relief_count: int,
    relief_payment: Mapping[str, int],
) -> tuple[Resources, dict[str, int]]:
    total, cleaned_units = compute_production_cost(
        unit_counts, relief_count, relief_payment
    )
    if not country.can_gain_oil:
        if total.oil > 0:
            raise ValueError("This nation cannot spend Oil.")
        if any(t not in ("inf", "art") for t in cleaned_units):
            raise ValueError("This nation can only produce Infantry and Artillery.")
    sp = country.stockpile
    if total.oil > sp.oil or total.iron > sp.iron or total.osr > sp.osr:
        raise ValueError("Insufficient resources for production order.")
    return total, cleaned_units


def apply_production_orders(
    round_state: RoundState,
    countries: Mapping[str, Country],
    production_orders: Mapping[str, Mapping],
    player_id: str,
) -> tuple[RoundState, dict[str, Country], dict[str, dict[str, int]]]:
    if round_state.phase != Phase.PRODUCTION:
        raise ValueError("Production can only be resolved during PRODUCTION phase.")

    next_countries: dict[str, Country] = {}
    produced_units_by_country: dict[str, dict[str, int]] = {}
    for cid, country in countries.items():
        order = production_orders.get(cid, {})
        unit_counts = order.get("units", {})
        relief_count = int(order.get("relief_count", 0))
        relief_payment = order.get("relief_payment", {})
        total_cost, cleaned_units = validate_production_order(
            country, unit_counts, relief_count, relief_payment
        )
        sp = country.stockpile
        next_stockpile = Resources(
            oil=sp.oil - total_cost.oil,
            iron=sp.iron - total_cost.iron,
            osr=sp.osr - total_cost.osr,
        )
        next_stress = max(0, country.stress - relief_count)
        next_countries[cid] = replace(
            country,
            stockpile=next_stockpile,
            stress=next_stress,
        )
        if cleaned_units:
            produced_units_by_country[cid] = cleaned_units

    next_round = round_state.advance(
        player_id,
        expected_round=round_state.round_number,
        expected_phase=Phase.PRODUCTION,
    )
    return next_round, next_countries, produced_units_by_country


def assign_production_unit(
    round_state: RoundState,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    production_pool: Mapping[str, Mapping[str, int]],
    pending_deployments: Mapping[str, Mapping[str, Mapping[str, int]]],
    country_id: str,
    tile_id: str,
    troop: str,
    count: int = 1,
) -> tuple[dict[str, dict[str, int]], dict[str, dict[str, dict[str, int]]]]:
    if round_state.phase != Phase.PRODUCTION:
        raise ValueError("Production assignment is only allowed during PRODUCTION phase.")
    country = countries.get(country_id)
    if country is None:
        raise ValueError(f"Unknown country {country_id!r}.")
    tile = tiles.get(tile_id)
    if tile is None or tile_id not in country.tile_ids:
        raise ValueError(f"Tile {tile_id!r} cannot produce units for {country_id}.")
    can_chn_mobilize = (
        country_id == "CHN"
        and troop == "inf"
        and tile.original_country_id == "CHN"
        and tile.victory_points > 0
    )
    if not tile.can_produce_units and not can_chn_mobilize:
        raise ValueError(f"Tile {tile_id!r} cannot produce units for {country_id}.")
    if troop in ("BB", "CV", "CR", "SS") and not tile.ports:
        raise ValueError(f"Naval units require a port in {tile_id!r}.")
    if tile.in_conflict:
        raise ValueError(f"Tile {tile_id!r} is in conflict.")
    if count <= 0:
        raise ValueError("Count must be positive.")

    pool_c = dict(production_pool.get(country_id, {}))
    if pool_c.get(troop, 0) < count:
        raise ValueError(f"Not enough {troop!r} in production pool.")

    deps_c = {tid: dict(u_d) for tid, u_d in pending_deployments.get(country_id, {}).items()}
    tile_deps = dict(deps_c.get(tile_id, {}))
    current_on_tile = sum(tile_deps.values())
    tile_limit = tile.production_unit_limit if tile.can_produce_units else tile.victory_points
    if current_on_tile + count > tile_limit:
        raise ValueError(
            f"Tile {tile_id!r} production limit ({tile_limit}) exceeded."
        )

    pool_c[troop] -= count
    if pool_c[troop] <= 0:
        pool_c.pop(troop, None)
    tile_deps[troop] = tile_deps.get(troop, 0) + count
    deps_c[tile_id] = tile_deps

    next_pool = {cid: dict(p) for cid, p in production_pool.items()}
    next_pool[country_id] = pool_c
    next_deps = {
        cid: {tid: dict(u_d) for tid, u_d in t_map.items()}
        for cid, t_map in pending_deployments.items()
    }
    next_deps[country_id] = deps_c
    return next_pool, next_deps


TRADE_BLOCK_SIZES: dict[str, int] = {
    "osr": 5,
    "iron": 3,
    "oil": 2,
}


def can_trade_with_neutral(
    country_id: str,
    neutral_tile: Tile,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    units: Mapping[tuple[str, str], Unit],
    round_traded_countries: tuple[str, ...],
) -> bool:
    if country_id == "CHN" or country_id in round_traded_countries:
        return False
    if neutral_tile.trade_resource not in TRADE_BLOCK_SIZES or neutral_tile.in_conflict:
        return False

    owner_by_tile: dict[str, str] = {}
    for cid, c in countries.items():
        for tid in c.tile_ids:
            owner_by_tile[tid] = cid

    neutral_owner = owner_by_tile.get(neutral_tile.id)
    if neutral_owner is not None:
        if are_enemies(country_id, neutral_owner):
            return False
    elif neutral_tile.pro_allied and country_id in AXIS_COUNTRIES:
        return False

    # Trade access by land
    for nb in neutral_tile.neighbor_ids:
        nb_tile = tiles.get(nb)
        if nb_tile is None or nb_tile.is_sea or nb_tile.in_conflict:
            continue
        nb_owner = owner_by_tile.get(nb)
        if nb_owner is not None and not are_enemies(country_id, nb_owner):
            return True

    # Trade access by sea
    if neutral_tile.port_usable and neutral_tile.ports:
        is_axis = country_id in AXIS_COUNTRIES
        for port in neutral_tile.ports:
            sea_tid = port.sea_tile
            has_enemy_cmd = False
            has_axis_navy = False
            for (uc, _), u in units.items():
                if u.tile_id != sea_tid or sum(u.strength.values()) <= 0:
                    continue
                if u.unit_type not in (UnitType.AIR_FORCE, UnitType.NAVY):
                    continue
                if are_enemies(country_id, uc):
                    has_enemy_cmd = True
                    break
                if is_axis and uc in AXIS_COUNTRIES and u.unit_type == UnitType.NAVY:
                    has_axis_navy = True
            if not has_enemy_cmd and (not is_axis or has_axis_navy):
                return True

    return False


def execute_trade(
    round_state: RoundState,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    units: Mapping[tuple[str, str], Unit],
    round_traded_countries: tuple[str, ...],
    country_id: str,
    neutral_tile_id: str,
    give_resource: str,
) -> tuple[dict[str, Country], tuple[str, ...]]:
    if round_state.phase != Phase.PRODUCTION:
        raise ValueError("Trade is only allowed during PRODUCTION phase.")
    country = countries.get(country_id)
    if country is None:
        raise ValueError(f"Unknown country {country_id!r}.")
    neutral_tile = tiles.get(neutral_tile_id)
    if neutral_tile is None:
        raise ValueError(f"Unknown tile {neutral_tile_id!r}.")
    if not can_trade_with_neutral(
        country_id, neutral_tile, countries, tiles, units, round_traded_countries
    ):
        raise ValueError(f"{country_id} cannot trade with {neutral_tile_id}.")
    recv_res = str(neutral_tile.trade_resource)
    if give_resource not in TRADE_BLOCK_SIZES or give_resource == recv_res:
        raise ValueError("Invalid trade resource selection.")

    give_amt = TRADE_BLOCK_SIZES[give_resource]
    recv_amt = TRADE_BLOCK_SIZES[recv_res]
    sp = country.stockpile
    sp_dict = {"oil": sp.oil, "iron": sp.iron, "osr": sp.osr}
    if sp_dict[give_resource] < give_amt:
        raise ValueError(f"Insufficient {give_resource} for trade (need {give_amt}).")

    sp_dict[give_resource] -= give_amt
    sp_dict[recv_res] += recv_amt
    next_countries = dict(countries)
    next_countries[country_id] = replace(
        country,
        stockpile=Resources(oil=sp_dict["oil"], iron=sp_dict["iron"], osr=sp_dict["osr"]),
    )
    return next_countries, (*round_traded_countries, country_id)


def unassign_production_unit(
    round_state: RoundState,
    production_pool: Mapping[str, Mapping[str, int]],
    pending_deployments: Mapping[str, Mapping[str, Mapping[str, int]]],
    country_id: str,
    tile_id: str,
    troop: str,
    count: int = 1,
) -> tuple[dict[str, dict[str, int]], dict[str, dict[str, dict[str, int]]]]:
    if round_state.phase != Phase.PRODUCTION:
        raise ValueError("Production unassignment is only allowed during PRODUCTION phase.")
    if count <= 0:
        raise ValueError("Count must be positive.")

    deps_c = {tid: dict(u_d) for tid, u_d in pending_deployments.get(country_id, {}).items()}
    tile_deps = dict(deps_c.get(tile_id, {}))
    if tile_deps.get(troop, 0) < count:
        raise ValueError(f"Not enough {troop!r} assigned on tile {tile_id!r}.")

    tile_deps[troop] -= count
    if tile_deps[troop] <= 0:
        tile_deps.pop(troop, None)
    if tile_deps:
        deps_c[tile_id] = tile_deps
    else:
        deps_c.pop(tile_id, None)

    pool_c = dict(production_pool.get(country_id, {}))
    pool_c[troop] = pool_c.get(troop, 0) + count

    next_pool = {cid: dict(p) for cid, p in production_pool.items()}
    next_pool[country_id] = pool_c
    next_deps = {
        cid: {tid: dict(u_d) for tid, u_d in t_map.items()}
        for cid, t_map in pending_deployments.items()
    }
    next_deps[country_id] = deps_c
    return next_pool, next_deps


TRADE_BLOCK_SIZES: dict[str, int] = {
    "osr": 5,
    "iron": 3,
    "oil": 2,
}


def can_trade_with_neutral(
    country_id: str,
    neutral_tile: Tile,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    units: Mapping[tuple[str, str], Unit],
    round_traded_countries: tuple[str, ...],
) -> bool:
    if country_id == "CHN" or country_id in round_traded_countries:
        return False
    if neutral_tile.trade_resource not in TRADE_BLOCK_SIZES or neutral_tile.in_conflict:
        return False

    owner_by_tile: dict[str, str] = {}
    for cid, c in countries.items():
        for tid in c.tile_ids:
            owner_by_tile[tid] = cid

    neutral_owner = owner_by_tile.get(neutral_tile.id)
    if neutral_owner is not None:
        if are_enemies(country_id, neutral_owner):
            return False
    elif neutral_tile.pro_allied and country_id in AXIS_COUNTRIES:
        return False

    # Trade access by land
    for nb in neutral_tile.neighbor_ids:
        nb_tile = tiles.get(nb)
        if nb_tile is None or nb_tile.is_sea or nb_tile.in_conflict:
            continue
        nb_owner = owner_by_tile.get(nb)
        if nb_owner is not None and not are_enemies(country_id, nb_owner):
            return True

    # Trade access by sea
    if neutral_tile.port_usable and neutral_tile.ports:
        is_axis = country_id in AXIS_COUNTRIES
        for port in neutral_tile.ports:
            sea_tid = port.sea_tile
            has_enemy_cmd = False
            has_axis_navy = False
            for (uc, _), u in units.items():
                if u.tile_id != sea_tid or sum(u.strength.values()) <= 0:
                    continue
                if u.unit_type not in (UnitType.AIR_FORCE, UnitType.NAVY):
                    continue
                if are_enemies(country_id, uc):
                    has_enemy_cmd = True
                    break
                if is_axis and uc in AXIS_COUNTRIES and u.unit_type == UnitType.NAVY:
                    has_axis_navy = True
            if not has_enemy_cmd and (not is_axis or has_axis_navy):
                return True

    return False


def execute_trade(
    round_state: RoundState,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    units: Mapping[tuple[str, str], Unit],
    round_traded_countries: tuple[str, ...],
    country_id: str,
    neutral_tile_id: str,
    give_resource: str,
) -> tuple[dict[str, Country], tuple[str, ...]]:
    if round_state.phase != Phase.PRODUCTION:
        raise ValueError("Trade is only allowed during PRODUCTION phase.")
    country = countries.get(country_id)
    if country is None:
        raise ValueError(f"Unknown country {country_id!r}.")
    neutral_tile = tiles.get(neutral_tile_id)
    if neutral_tile is None:
        raise ValueError(f"Unknown tile {neutral_tile_id!r}.")
    if not can_trade_with_neutral(
        country_id, neutral_tile, countries, tiles, units, round_traded_countries
    ):
        raise ValueError(f"{country_id} cannot trade with {neutral_tile_id}.")
    recv_res = str(neutral_tile.trade_resource)
    if give_resource not in TRADE_BLOCK_SIZES or give_resource == recv_res:
        raise ValueError("Invalid trade resource selection.")

    give_amt = TRADE_BLOCK_SIZES[give_resource]
    recv_amt = TRADE_BLOCK_SIZES[recv_res]
    sp = country.stockpile
    sp_dict = {"oil": sp.oil, "iron": sp.iron, "osr": sp.osr}
    if sp_dict[give_resource] < give_amt:
        raise ValueError(f"Insufficient {give_resource} for trade (need {give_amt}).")

    sp_dict[give_resource] -= give_amt
    sp_dict[recv_res] += recv_amt
    next_countries = dict(countries)
    next_countries[country_id] = replace(
        country,
        stockpile=Resources(oil=sp_dict["oil"], iron=sp_dict["iron"], osr=sp_dict["osr"]),
    )
    return next_countries, (*round_traded_countries, country_id)
