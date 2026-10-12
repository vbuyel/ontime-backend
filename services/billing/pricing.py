"""What an organization and a client are charged.

Organization, monthly, USD:

* ``org_base_amount`` — $15 for the administrator
* ``org_personnel_amount`` — $3 for each live master
* ``org_service_amount`` — $0.50 for each live catalogue service

A catalogue service is billed once. It can be assigned to only one master.

The client pays the platform fee once per booking (in the service currency) and
may add an optional AI Result subscription at ``ai_result_amount`` in ``ai_result_currency`` (BYN).
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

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


def pricing_manifest() -> dict[str, Any]:
    """Complete platform financial and pricing structure rules."""
    return {
        "organization": {
            "currency": "USD",
            "base_amount": money(settings.org_base_amount),  # $15.00 for admin
            "personnel_unit_amount": money(settings.org_personnel_amount),  # $3.00 per master
            "service_unit_amount": money(settings.org_service_amount),  # $0.50 per service
            "trial_days": settings.subscription_trial_days,
            "overdue_deletion_days": settings.overdue_deletion_days,
        },
        "client": {
            "service_payment_scenarios": {
                "scenario_a": {
                    "code": "on_site",
                    "title": "Оплата ТОЛЬКО комиссии платформы (Услуга на месте)",
                    "hold_online": "platform_fee",
                    "charged_online": "platform_fee",
                    "paid_at_salon": "service_amount",
                    "acquiring_rate": "2.5%",
                },
                "scenario_b": {
                    "code": "prepaid",
                    "title": "Оплата услуги и комиссии платформы за один раз (Сплитование)",
                    "hold_online": "service_amount + platform_fee",
                    "charged_online": "service_amount + platform_fee",
                    "paid_at_salon": "0.00",
                    "acquiring_rate": "2.5%",
                    "split_rules": {
                        "receiver_salon": "100% of service amount (0 fee deducted)",
                        "receiver_platform": "platform_fee - 2.5% acquiring fee of total amount",
                    },
                },
            },
            "platform_fee": {
                "currency": "BYN",
                "rate": str(settings.platform_fee_rate),  # 3.5%
                "floor": str(settings.platform_fee_floor),  # 1.00 BYN
            },
            "ai_result": {
                "currency": settings.ai_result_currency,
                "amount": money(settings.ai_result_amount),  # 29.99 BYN / month, optional
                "monthly_quota": settings.ai_monthly_quota,
                "daily_quota": settings.ai_daily_quota,
            },
        },
    }

