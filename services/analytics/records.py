"""Values returned by the analytics repository."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from services.shared.base_record import BaseRecord


@dataclass(frozen=True, kw_only=True)
class DashboardRecord(BaseRecord):
    today_bookings: int
    monthly_revenue: Decimal
    currency: str
    new_customers: int
    occupancy_rate: float


@dataclass(frozen=True, kw_only=True)
class ServiceRevenueRecord(BaseRecord):
    service_id: str
    service_name: str
    bookings: int
    revenue: Decimal


@dataclass(frozen=True, kw_only=True)
class DayRevenueRecord(BaseRecord):
    date: str
    bookings: int
    revenue: Decimal


@dataclass(frozen=True, kw_only=True)
class RevenueRecord(BaseRecord):
    currency: str
    total_revenue: Decimal
    by_service: list[ServiceRevenueRecord]
    by_day: list[DayRevenueRecord]


@dataclass(frozen=True, kw_only=True)
class DashboardWindow:
    """The organization's local "today" and "this month" as UTC ``[start, end)`` bounds."""

    day_start: datetime
    day_end: datetime
    local_day: date
    month_start: datetime
    month_end: datetime
