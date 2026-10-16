"""Analytics domain service: turns the organization's local calendar into UTC windows."""
from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from services.analytics.base import AbstractAnalyticsService
from services.exceptions import ValidationError
from services.organizations.base import AbstractOrganizationService

from .models import (
    BookingsReport,
    DashboardStats,
    DayRevenue,
    RevenueReport,
    ServiceRevenue,
)
from .records import DashboardWindow
from .repository import AbstractAnalyticsRepository

MAX_RANGE_DAYS = 366
_STATUSES = ("held", "confirmed", "completed", "cancelled", "no_show", "expired")
_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _utc_start_of(day: date, tz: ZoneInfo) -> datetime:
    return datetime.combine(day, time.min, tz).astimezone(UTC)


def _next_month(first: date) -> date:
    return (first.replace(day=28) + timedelta(days=4)).replace(day=1)


class AnalyticsService(AbstractAnalyticsService):
    def __init__(
        self,
        organizations: AbstractOrganizationService,
        store: AbstractAnalyticsRepository,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._orgs = organizations
        self._store = store
        self._clock = clock

    def dashboard(self, organization_id: str) -> DashboardStats:
        tz = self._tz(organization_id)
        today = self._clock().astimezone(tz).date()
        month_first = today.replace(day=1)
        window = DashboardWindow(
            day_start=_utc_start_of(today, tz),
            day_end=_utc_start_of(today + timedelta(days=1), tz),
            local_day=today,
            month_start=_utc_start_of(month_first, tz),
            month_end=_utc_start_of(_next_month(month_first), tz),
        )
        raw = self._store.dashboard(uuid.UUID(organization_id), window)
        return DashboardStats(**raw.to_dict())

    def revenue(self, organization_id: str, month: str | None = None) -> RevenueReport:
        """Revenue of completed visits in *month* (``YYYY-MM``, default: the current one)."""
        tz = self._tz(organization_id)
        first = self._month_start(month, tz)
        raw = self._store.revenue(
            uuid.UUID(organization_id),
            start=_utc_start_of(first, tz),
            end=_utc_start_of(_next_month(first), tz),
            timezone=str(tz),
        )
        return RevenueReport(
            month=first.strftime("%Y-%m"),
            total_revenue=raw.total_revenue,
            currency=raw.currency,
            breakdown_by_service=[ServiceRevenue(**r.to_dict()) for r in raw.by_service],
            breakdown_by_day=[DayRevenue(**r.to_dict()) for r in raw.by_day],
        )

    def bookings(
        self, organization_id: str, from_date: date | None = None, to_date: date | None = None
    ) -> BookingsReport:
        """Booking counts per status for visits starting between two local dates (inclusive)."""
        tz = self._tz(organization_id)
        today = self._clock().astimezone(tz).date()
        start_day, end_day = _date_range(from_date or today.replace(day=1), to_date or today)
        counts = self._store.booking_counts(
            uuid.UUID(organization_id),
            start=_utc_start_of(start_day, tz),
            end=_utc_start_of(end_day + timedelta(days=1), tz),
        )
        per_status = {f"{status}_bookings": counts.get(status, 0) for status in _STATUSES}
        return BookingsReport(
            from_date=start_day.isoformat(),
            to_date=end_day.isoformat(),
            total_bookings=sum(counts.values()),
            **per_status,
        )

    def _month_start(self, month: str | None, tz: ZoneInfo) -> date:
        """The first day of *month* (``YYYY-MM``), or of the organization's current month."""
        if month is None:
            return self._clock().astimezone(tz).date().replace(day=1)
        if not _MONTH_RE.match(month):
            raise ValidationError("month must be in YYYY-MM format")
        return date(int(month[:4]), int(month[5:7]), 1)

    def _tz(self, organization_id: str) -> ZoneInfo:
        return ZoneInfo(self._orgs.get(organization_id).timezone)


def _date_range(start_day: date, end_day: date) -> tuple[date, date]:
    if start_day > end_day:
        raise ValidationError("from_date must not be later than to_date")
    if (end_day - start_day).days >= MAX_RANGE_DAYS:
        raise ValidationError(f"The range may not exceed {MAX_RANGE_DAYS} days")
    return start_day, end_day
