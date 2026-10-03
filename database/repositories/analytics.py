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

from sqlalchemy import Date, func, or_, select, text
from sqlalchemy.orm import Session

from database.models.booking import BookingRow
from database.models.catalog import ServiceRow
from database.models.customer import OrganizationCustomerRow

from .base import BaseSqlRepository
from .booking import _is_live

_ZERO = Decimal("0")


def _in_window(start: datetime, end: datetime) -> list[Any]:
    return [BookingRow.starts_at >= start, BookingRow.starts_at < end]


class SqlAnalyticsRepository(BaseSqlRepository):
    def dashboard(
        self,
        organization_id: uuid.UUID,
        *,
        day_start: datetime,
        day_end: datetime,
        local_day: date,
        month_start: datetime,
        month_end: datetime,
    ) -> dict:
        with self._session() as s:
            # Bookings that really take place: live ones plus finished visits
            # (cancelled / expired holds are not "appointments today").
            counted = or_(_is_live(), BookingRow.status.in_(("completed", "no_show")))
            today = s.execute(
                select(func.count(BookingRow.id)).where(
                    BookingRow.organization_id == organization_id,
                    counted,
                    *_in_window(day_start, day_end),
                )
            ).scalar_one()
            booked_minutes = s.execute(
                select(
                    func.coalesce(
                        func.sum(func.extract("epoch", BookingRow.ends_at - BookingRow.starts_at)), 0
                    )
                    / 60
                ).where(
                    BookingRow.organization_id == organization_id,
                    counted,
                    *_in_window(day_start, day_end),
                )
            ).scalar_one()
            capacity = s.execute(
                text(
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
                ),
                {"weekday": local_day.weekday(), "day": local_day, "org": organization_id},
            ).scalar_one()
            currency, revenue = self._revenue_total(s, organization_id, month_start, month_end)
            new_customers = s.execute(
                select(func.count()).where(
                    OrganizationCustomerRow.organization_id == organization_id,
                    OrganizationCustomerRow.created_at >= month_start,
                    OrganizationCustomerRow.created_at < month_end,
                )
            ).scalar_one()

        capacity = float(capacity or 0)
        occupancy = min(float(booked_minutes or 0) / capacity, 1.0) if capacity > 0 else 0.0
        return {
            "today_bookings": today,
            "monthly_revenue": revenue,
            "currency": currency,
            "new_customers": new_customers,
            "occupancy_rate": round(occupancy, 4),
        }

    def revenue(
        self, organization_id: uuid.UUID, *, start: datetime, end: datetime, timezone: str
    ) -> dict:
        with self._session() as s:
            currency, total = self._revenue_total(s, organization_id, start, end)
            base = [
                BookingRow.organization_id == organization_id,
                BookingRow.status == "completed",
                BookingRow.price_currency == currency,
                *_in_window(start, end),
            ]
            revenue_sum = func.sum(BookingRow.price_amount)
            by_service = s.execute(
                select(
                    BookingRow.service_id,
                    ServiceRow.name,
                    func.count(BookingRow.id),
                    revenue_sum,
                )
                .join(ServiceRow, ServiceRow.id == BookingRow.service_id)
                .where(*base)
                .group_by(BookingRow.service_id, ServiceRow.name)
                .order_by(revenue_sum.desc(), ServiceRow.name)
            ).all()
            local_day = func.cast(func.timezone(timezone, BookingRow.starts_at), Date)
            by_day = s.execute(
                select(local_day, func.count(BookingRow.id), revenue_sum)
                .where(*base)
                .group_by(local_day)
                .order_by(local_day)
            ).all()
        return {
            "currency": currency,
            "total_revenue": total,
            "by_service": [
                {
                    "service_id": str(service_id),
                    "service_name": name,
                    "bookings": count,
                    "revenue": amount,
                }
                for service_id, name, count, amount in by_service
            ],
            "by_day": [
                {"date": day.isoformat(), "bookings": count, "revenue": amount}
                for day, count, amount in by_day
            ],
        }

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

    # ------------------------------------------------------------------
    @staticmethod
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
        if row is None:
            return "USD", _ZERO
        return row[0], row[1]
