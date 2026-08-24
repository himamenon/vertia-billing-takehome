"""
Tiered pricing math, isolated as a pure function so it can be unit tested without
touching the database. This is the single place "$0.001/unit" becomes an integer
number of cents — get this wrong and every invoice is wrong, so it stays small
and simple on purpose.

Convention: rate_micros is price per unit in micro-cents (1,000,000 micro-cents
= 1 cent = $0.01). This avoids representing rates like $0.0005/unit as a float.
"""
from dataclasses import dataclass

MICROS_PER_CENT = 1_000_000


@dataclass(frozen=True)
class TierLineItem:
    tier_label: str
    units: int
    rate_micros: int
    amount_cents: int


def price_tiers(total_units: int, tiers: list) -> list:
    """tiers: ordered list of {"upto": int|None, "rate_micros": int}. The last
    tier's "upto" must be None (unbounded). Returns one TierLineItem per tier that
    actually has units in it — a customer who stays entirely within the free tier
    gets one line item, not three with two showing zero units.
    """
    line_items = []
    remaining = total_units
    floor = 0

    for tier in tiers:
        upto = tier["upto"]
        rate_micros = tier["rate_micros"]
        tier_capacity = (upto - floor) if upto is not None else remaining
        units_in_tier = min(remaining, tier_capacity) if tier_capacity is not None else remaining
        units_in_tier = max(units_in_tier, 0)

        if units_in_tier > 0:
            amount_cents = round(units_in_tier * rate_micros / MICROS_PER_CENT)
            label = f"{floor:,}-{upto:,} units" if upto is not None else f"{floor:,}+ units"
            if rate_micros == 0:
                label += " (free)"
            line_items.append(
                TierLineItem(
                    tier_label=label, units=units_in_tier, rate_micros=rate_micros, amount_cents=amount_cents
                )
            )

        remaining -= units_in_tier
        floor = upto if upto is not None else floor
        if remaining <= 0:
            break

    return line_items
