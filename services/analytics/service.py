"""Analytics domain service: turns the organization's local calendar into UTC windows."""
from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

from services.exceptions import ValidationError
from services.organizations.service import OrganizationService

from .models import (
    BookingsReport,
    DashboardStats,
    DayRevenue,
    RevenueReport,
    ServiceRevenue,
)

MAX_RANGE_DAYS = 366
_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


class AnalyticsStore(Protocol):
    def dashboard(
        self,
        organization_id: uuid.UUID,
        *,
        day_start: datetime,
        day_end: datetime,
        local_day: date,
        month_start: datetime,
        month_end: datetime,
    ) -> dict: ...
    def revenue(
        self, organization_id: uuid.UUID, *, start: datetime, end: datetime, timezone: str
    ) -> dict: ...
    def booking_counts(
        self, organization_id: uuid.UUID, *, start: datetime, end: datetime
    ) -> dict[str, int]: ...


def _utc_start_of(day: date, tz: ZoneInfo) -> datetime:
    return datetime.combine(day, time.min, tz).astimezone(UTC)


def _next_month(first: date) -> date:
    return (first.replace(day=28) + timedelta(days=4)).replace(day=1)


class AnalyticsService:
    def __init__(
        self,
        organizations: OrganizationService,
        store: AnalyticsStore,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._orgs = organizations
        self._store = store
        self._clock = clock

    def dashboard(self, organization_id: str) -> DashboardStats:
        tz = self._tz(organization_id)
        today = self._clock().astimezone(tz).date()
        month_first = today.replace(day=1)
        raw = self._store.dashboard(
            uuid.UUID(organization_id),
            day_start=_utc_start_of(today, tz),
            day_end=_utc_start_of(today + timedelta(days=1), tz),
            local_day=today,
            month_start=_utc_start_of(month_first, tz),
            month_end=_utc_start_of(_next_month(month_first), tz),
        )
        return DashboardStats(**raw)

    def revenue(self, organization_id: str, month: str | None = None) -> RevenueReport:
        """Revenue of completed visits in *month* (``YYYY-MM``, default: the current one)."""
        tz = self._tz(organization_id)
        if month is None:
            first = self._clock().astimezone(tz).date().replace(day=1)
        else:
            if not _MONTH_RE.match(month):
                raise ValidationError("month must be in YYYY-MM format")
            first = date(int(month[:4]), int(month[5:7]), 1)
        raw = self._store.revenue(
            uuid.UUID(organization_id),
            start=_utc_start_of(first, tz),
            end=_utc_start_of(_next_month(first), tz),
            timezone=str(tz),
        )
        return RevenueReport(
            month=first.strftime("%Y-%m"),
            total_revenue=raw["total_revenue"],
            currency=raw["currency"],
            breakdown_by_service=[ServiceRevenue(**r) for r in raw["by_service"]],
            breakdown_by_day=[DayRevenue(**r) for r in raw["by_day"]],
        )

    def bookings(
        self, organization_id: str, from_date: date | None = None, to_date: date | None = None
    ) -> BookingsReport:
        """Booking counts per status for visits starting between two local dates (inclusive)."""
        tz = self._tz(organization_id)
        today = self._clock().astimezone(tz).date()
        start_day = from_date or today.replace(day=1)
        end_day = to_date or today
        if start_day > end_day:
            raise ValidationError("from_date must not be later than to_date")
        if (end_day - start_day).days >= MAX_RANGE_DAYS:
            raise ValidationError(f"The range may not exceed {MAX_RANGE_DAYS} days")
        counts = self._store.booking_counts(
            uuid.UUID(organization_id),
            start=_utc_start_of(start_day, tz),
            end=_utc_start_of(end_day + timedelta(days=1), tz),
        )
        return BookingsReport(
            from_date=start_day.isoformat(),
            to_date=end_day.isoformat(),
            total_bookings=sum(counts.values()),
            held_bookings=counts.get("held", 0),
            confirmed_bookings=counts.get("confirmed", 0),
            completed_bookings=counts.get("completed", 0),
            cancelled_bookings=counts.get("cancelled", 0),
            no_show_bookings=counts.get("no_show", 0),
            expired_bookings=counts.get("expired", 0),
        )

    def _tz(self, organization_id: str) -> ZoneInfo:
        return ZoneInfo(self._orgs.get(organization_id).timezone)
