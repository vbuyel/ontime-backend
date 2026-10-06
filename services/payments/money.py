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


def user_fee(service_amount: Decimal, rate: Decimal, floor: Decimal) -> Decimal:
    """User fee: ``floor``, or ``rate`` of the price when that percent is larger.

    The product rule is 1.00 BYN, or 3.5% when 3.5% is greater than 1.00. Both
    numbers are in the service currency (the catalogue prices the visit in BYN).
    """
    percent = platform_fee(service_amount, rate)
    minimum = money(floor)
    if percent > minimum:
        return percent
    return minimum


def to_minor(amount: Decimal) -> int:
    """Stripe amounts are integers in the smallest unit (2-decimal currencies only)."""
    return int((money(amount) * 100).to_integral_value(rounding=ROUND_HALF_UP))
