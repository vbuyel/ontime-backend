"""What an organization and a client are charged.

Organization, monthly, USD:

* ``org_base_amount`` — $15 for the administrator
* ``org_personnel_amount`` — $3 for each live master
* ``org_service_amount`` — $0.50 for each live catalogue service

A catalogue service is billed once. It can be assigned to only one master.

The client pays the platform fee once per booking (in the service currency) and
may add an optional AI Result subscription at ``ai_result_amount`` USD.
"""
from __future__ import annotations

from decimal import Decimal

from core.config import settings
from services.payments.money import money


def organization_quote(personnel_count: int, service_count: int) -> dict[str, Decimal | int | str]:
    """Monthly organization bill for the current masters and services."""
    personnel = money(settings.org_personnel_amount * personnel_count)
    services = money(settings.org_service_amount * service_count)
    return {
        "currency": "USD",
        "base_amount": money(settings.org_base_amount),
        "personnel_count": personnel_count,
        "personnel_unit_amount": money(settings.org_personnel_amount),
        "personnel_amount": personnel,
        "service_count": service_count,
        "service_unit_amount": money(settings.org_service_amount),
        "service_amount": services,
        "monthly_amount": money(settings.org_base_amount + personnel + services),
    }
