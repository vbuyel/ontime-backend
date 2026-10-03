"""Money arithmetic: Decimal only, ``ROUND_HALF_UP`` to 2 places."""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")


def money(value: Decimal | int | str | float) -> Decimal:
    """Normalise to a 2-place Decimal (floats go through ``str`` to avoid binary noise)."""
    if not isinstance(value, Decimal):
        value = Decimal(str(value))
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def platform_fee(service_amount: Decimal, rate: Decimal) -> Decimal:
    return money(money(service_amount) * rate)


def to_minor(amount: Decimal) -> int:
    """Stripe amounts are integers in the smallest unit (2-decimal currencies only)."""
    return int((money(amount) * 100).to_integral_value(rounding=ROUND_HALF_UP))
