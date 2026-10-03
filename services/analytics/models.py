"""Analytics response models."""
from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel


class DashboardStats(BaseModel):
    """KPIs of the business-local "today" and "this month"."""

    today_bookings: int
    monthly_revenue: Decimal
    currency: str = "USD"
    new_customers: int
    occupancy_rate: float


class ServiceRevenue(BaseModel):
    service_id: str
    service_name: str
    bookings: int
    revenue: Decimal


class DayRevenue(BaseModel):
    date: str
    bookings: int
    revenue: Decimal


class RevenueReport(BaseModel):
    month: str
    total_revenue: Decimal
    currency: str = "USD"
    breakdown_by_service: list[ServiceRevenue]
    breakdown_by_day: list[DayRevenue]


class BookingsReport(BaseModel):
    from_date: str
    to_date: str
    total_bookings: int
    held_bookings: int = 0
    confirmed_bookings: int = 0
    completed_bookings: int
    cancelled_bookings: int
    no_show_bookings: int
    expired_bookings: int = 0
