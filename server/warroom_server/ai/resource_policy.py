"""Pay flexible costs from replenishable surplus, keeping a usable production mix."""
from collections import Counter
from dataclasses import asdict

from ..game.economy import expected_country_income


def flexible_payment(state, cid, amount, allowed=("iron", "osr", "oil")):
    country = state.countries[cid]
    stock = asdict(country.stockpile)
    income = asdict(expected_country_income(country, state.countries, state.tiles))
    # Protect the resources needed for feasible armor orders, then basic infantry
    # and one bid. Do not count future income as spendable this turn.
    armor = min(stock["oil"], stock["iron"] // 2, stock["osr"])
    reserve = {"iron": 2 * armor, "osr": armor + 2, "oil": armor + 1}
    payment = Counter()
    for _ in range(amount):
        available = [k for k in allowed if stock[k] > 0]
        if not available:
            return {}
        def surplus(k):
            # Compare amounts in armor-equivalent units. Prefer preserving oil on ties.
            spare = stock[k] - reserve[k]
            return (spare > 0, (spare + 0.25 * income[k]) / (2 if k == "iron" else 1), k != "oil")
        resource = max(available, key=surplus)
        payment[resource] += 1
        stock[resource] -= 1
    return dict(payment)
