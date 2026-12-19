from collections.abc import Mapping
from dataclasses import dataclass, replace

from .models import Country, CountryStatus, Resources, Tile
from .phases import Phase, RoundState


@dataclass(frozen=True)
class EconomyResult:
    round_state: RoundState
    countries: dict[str, Country]


def settle_economy(
    round_state: RoundState,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
    player_id: str,
    *,
    expected_round: int,
) -> EconomyResult:
    """Return updated countries and the next phase as one result."""
    next_round_state = round_state.advance(
        player_id, expected_round=expected_round, expected_phase=Phase.ECONOMY
    )

    claimed_tiles: set[str] = set()
    updated_countries: dict[str, Country] = {}
    for country_id, country in countries.items():
        income = Resources(0, 0, 0)
        for tile_id in country.tile_ids:
            if tile_id in claimed_tiles:
                raise ValueError(f"Tile {tile_id} is listed more than once as controlled.")
            if tile_id not in tiles:
                raise ValueError(f"Controlled tile {tile_id} is missing.")
            tile = tiles[tile_id]
            if tile.is_sea:
                raise ValueError(f"Sea tile {tile_id} cannot be controlled.")
            claimed_tiles.add(tile_id)
            if (
                not country.is_collapsed
                and country.status not in (CountryStatus.ECONOMIC_COLLAPSE, CountryStatus.MASS_DESERTIONS)
            ):
                income += _production(tile, countries)

        if not country.can_gain_oil:
            income = replace(income, oil=0)
        updated_countries[country_id] = replace(
            country, income=income, stockpile=country.stockpile + income
        )

    return EconomyResult(next_round_state, updated_countries)


def expected_country_income(
    country: Country,
    countries: Mapping[str, Country],
    tiles: Mapping[str, Tile],
) -> Resources:
    """Compute a country's live expected next-round income from currently controlled tiles."""
    if country.is_collapsed or country.status in (
        CountryStatus.ECONOMIC_COLLAPSE,
        CountryStatus.MASS_DESERTIONS,
    ):
        return Resources(0, 0, 0)
    income = Resources(0, 0, 0)
    for tile_id in country.tile_ids:
        tile = tiles.get(tile_id)
        if tile is None or tile.is_sea:
            continue
        income += _production(tile, countries, strict=False)
    if not country.can_gain_oil:
        income = replace(income, oil=0)
    return income


def _production(tile: Tile, countries: Mapping[str, Country], strict: bool = True) -> Resources:
    depleted = tile.in_conflict
    if tile.original_country_id is not None:
        original = countries.get(tile.original_country_id)
        if original is None:
            raise ValueError(f"Tile {tile.id} refers to an unknown original country.")
        depleted = depleted or original.is_collapsed

    if not depleted:
        return tile.base_production
    if tile.conflict_production is not None:
        return tile.conflict_production
    if strict:
        raise ValueError(f"Tile {tile.id} is missing conflict_production.")
    base = tile.base_production
    if base.oil > 0:
        return Resources(base.oil - 1, base.iron, base.osr)
    if base.iron > 0:
        return Resources(base.oil, base.iron - 1, base.osr)
    if base.osr > 0:
        return Resources(base.oil, base.iron, base.osr - 1)
    return Resources(0, 0, 0)
