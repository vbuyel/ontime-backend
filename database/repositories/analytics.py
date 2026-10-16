"""Read-only aggregates for the admin analytics endpoints (phase 4.5).

Every query is scoped to one organization and to a half-open UTC window
``[start, end)`` computed by the service from the organization's timezone, so
"today" and "this month" mean the business's local day / month.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, Date, func, or_, select, text
from sqlalchemy.orm import Session

from database.models.booking import BookingRow
from database.models.catalog import ServiceRow
from database.models.customer import OrganizationCustomerRow
from services.analytics.records import (
    DashboardRecord,
    DashboardWindow,
    DayRevenueRecord,
    RevenueRecord,
    ServiceRevenueRecord,
)
from services.analytics.repository import AbstractAnalyticsRepository

from .base import BaseSqlRepository
from .booking import _is_live

_ZERO = Decimal("0")
# Minutes the organization's live masters work on one local day (exceptions win).
_CAPACITY_SQL = text(
    """
    SELECT COALESCE(SUM(EXTRACT(EPOCH FROM (
        CASE WHEN se.id IS NOT NULL
             THEN CASE WHEN se.unavailable THEN NULL
                       ELSE se.work_end - se.work_start END
             ELSE wh.work_end - wh.work_start END
    ))) / 60, 0)
    FROM personnel p
    LEFT JOIN working_hours wh
           ON wh.personnel_id = p.id AND wh.weekday = :weekday
    LEFT JOIN schedule_exceptions se
           ON se.personnel_id = p.id AND se.day = :day
    WHERE p.organization_id = :org AND p.deleted_at IS NULL
    """
)


def _in_window(start: datetime, end: datetime) -> list[Any]:
    return [BookingRow.starts_at >= start, BookingRow.starts_at < end]


def _taking_place(organization_id: uuid.UUID, start: datetime, end: datetime) -> list[Any]:
    """Bookings that really take place: live ones plus finished visits (cancelled /
    expired holds are not "appointments today")."""
    counted = or_(_is_live(), BookingRow.status.in_(("completed", "no_show")))
    return [BookingRow.organization_id == organization_id, counted, *_in_window(start, end)]


class SqlAnalyticsRepository(BaseSqlRepository, AbstractAnalyticsRepository):
    def dashboard(self, organization_id: uuid.UUID, window: DashboardWindow) -> DashboardRecord:
        today = _taking_place(organization_id, window.day_start, window.day_end)
        with self._session() as s:
            count = s.execute(select(func.count(BookingRow.id)).where(*today)).scalar_one()
            booked = s.execute(select(_minutes()).where(*today)).scalar_one()
            capacity = _capacity_minutes(s, organization_id, window.local_day)
            currency, revenue = _revenue_total(
                s, organization_id, window.month_start, window.month_end
            )
            new_customers = _new_customers(s, organization_id, window)
        return DashboardRecord(
            today_bookings=count,
            monthly_revenue=revenue,
            currency=currency,
            new_customers=new_customers,
            occupancy_rate=_occupancy(float(booked or 0), capacity),
        )

    def revenue(
        self, organization_id: uuid.UUID, *, start: datetime, end: datetime, timezone: str
    ) -> RevenueRecord:
        with self._session() as s:
            currency, total = _revenue_total(s, organization_id, start, end)
            completed = [
                BookingRow.organization_id == organization_id,
                BookingRow.status == "completed",
                BookingRow.price_currency == currency,
                *_in_window(start, end),
            ]
            by_service = _revenue_by_service(s, completed)
            by_day = _revenue_by_day(s, completed, timezone)
        return RevenueRecord(
            currency=currency, total_revenue=total, by_service=by_service, by_day=by_day
        )

    def booking_counts(
        self, organization_id: uuid.UUID, *, start: datetime, end: datetime
    ) -> dict[str, int]:
        """``{status: count}`` of the bookings starting in the window (all statuses)."""
        with self._session() as s:
            rows = s.execute(
                select(BookingRow.status, func.count(BookingRow.id))
                .where(BookingRow.organization_id == organization_id, *_in_window(start, end))
                .group_by(BookingRow.status)
            ).all()
        return {status: count for status, count in rows}


def _minutes() -> ColumnElement[Any]:
    seconds = func.extract("epoch", BookingRow.ends_at - BookingRow.starts_at)
    return func.coalesce(func.sum(seconds), 0) / 60


def _capacity_minutes(s: Session, organization_id: uuid.UUID, day: date) -> float:
    params = {"weekday": day.weekday(), "day": day, "org": organization_id}
    return float(s.execute(_CAPACITY_SQL, params).scalar_one() or 0)


def _occupancy(booked: float, capacity: float) -> float:
    return round(min(booked / capacity, 1.0), 4) if capacity > 0 else 0.0


def _new_customers(s: Session, organization_id: uuid.UUID, window: DashboardWindow) -> int:
    created = OrganizationCustomerRow.created_at
    count: int = s.execute(
        select(func.count()).where(
            OrganizationCustomerRow.organization_id == organization_id,
            created >= window.month_start,
            created < window.month_end,
        )
    ).scalar_one()
    return count


def _revenue_total(
    s: Session, organization_id: uuid.UUID, start: datetime, end: datetime
) -> tuple[str, Decimal]:
    """Revenue of completed visits. Single-currency per report: the dominant currency."""
    amount = func.sum(BookingRow.price_amount)
    row = s.execute(
        select(BookingRow.price_currency, amount)
        .where(
            BookingRow.organization_id == organization_id,
            BookingRow.status == "completed",
            *_in_window(start, end),
        )
        .group_by(BookingRow.price_currency)
        .order_by(amount.desc())
        .limit(1)
    ).first()
    return ("USD", _ZERO) if row is None else (row[0], row[1])


def _revenue_by_service(s: Session, completed: list[Any]) -> list[ServiceRevenueRecord]:
    revenue = func.sum(BookingRow.price_amount)
    rows = s.execute(
        select(BookingRow.service_id, ServiceRow.name, func.count(BookingRow.id), revenue)
        .join(ServiceRow, ServiceRow.id == BookingRow.service_id)
        .where(*completed)
        .group_by(BookingRow.service_id, ServiceRow.name)
        .order_by(revenue.desc(), ServiceRow.name)
    ).all()
    return [
        ServiceRevenueRecord(
            service_id=str(service_id), service_name=name, bookings=count, revenue=amount
        )
        for service_id, name, count, amount in rows
    ]


def _revenue_by_day(s: Session, completed: list[Any], timezone: str) -> list[DayRevenueRecord]:
    local_day = func.cast(func.timezone(timezone, BookingRow.starts_at), Date)
    rows = s.execute(
        select(local_day, func.count(BookingRow.id), func.sum(BookingRow.price_amount))
        .where(*completed)
        .group_by(local_day)
        .order_by(local_day)
    ).all()
    return [
        DayRevenueRecord(date=day.isoformat(), bookings=count, revenue=amount)
        for day, count, amount in rows
    ]
