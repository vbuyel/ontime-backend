import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.domain.clock import MINSK
from app.domain.entities import Client, Organization, Record, Service, Staff
from app.domain.errors import CalendarUnavailable, InvalidCredential
from app.domain.ports import Span
from app.domain.services.calendar_sync import CalendarSyncService

log = logging.getLogger(__name__)

Period = Literal["day", "week", "month"]


def period_days(period: Period, today: date) -> tuple[date, date]:
    """The Minsk calendar day, Monday-to-Sunday week or month that holds `today`: first day, day after the last."""
    if period == "day":
        return today, today + timedelta(days=1)
    if period == "week":
        start = today - timedelta(days=today.weekday())
        return start, start + timedelta(days=7)
    start = today.replace(day=1)
    return start, (start + timedelta(days=32)).replace(day=1)


def percent(part: int, whole: int) -> int | None:
    return round(100 * part / whole) if whole else None


@dataclass(frozen=True)
class MasterLoad:
    """`working_min`: None when the master's working hours cannot be read (no Google calendar, Google down)."""

    staff_id: int
    name: str
    records: int
    booked_min: int
    working_min: int | None

    @property
    def load(self) -> int | None:
        return percent(self.booked_min, self.working_min or 0)


@dataclass(frozen=True)
class Summary:
    starts_at: datetime
    ends_at: datetime
    records: int
    revenue: Decimal
    new_clients: int
    staff: list[MasterLoad]

    @property
    def load(self) -> int | None:
        """Booked time of the masters whose hours are known over their working time."""
        known = [master for master in self.staff if master.working_min is not None]
        return percent(sum(m.booked_min for m in known), sum(m.working_min or 0 for m in known))


class AnalyticsService:
    """The «Аналитика» page: records that are not declined or cancelled (pending ones included) starting in the
    period, revenue at the services' current prices, clients first seen in the period, and how much of each master's
    working hours (read live from Google) the records take."""

    def __init__(
        self, session: Session, calendars: CalendarSyncService, now: Callable[[], datetime] = lambda: datetime.now(UTC)
    ) -> None:
        self.session = session
        self.calendars = calendars
        self.now = now

    def summary(self, org: Organization, period: Period) -> Summary:
        first, after = period_days(period, self.now().astimezone(MINSK).date())
        start, end = (datetime.combine(day, time(), MINSK) for day in (first, after))
        booked = {
            staff_id: (count, revenue, int(seconds) // 60)
            for staff_id, count, revenue, seconds in self.session.execute(
                select(
                    Record.staff_id,
                    func.count(),
                    func.sum(Service.price),
                    func.sum(func.extract("epoch", Record.ends_at - Record.starts_at)),
                )
                .join(Service)
                .where(Service.organization_id == org.id, Record.starts_at >= start, Record.starts_at < end)
                .group_by(Record.staff_id)
            )
        }
        staff = list(
            self.session.scalars(
                select(Staff)
                .where(Staff.organization_id == org.id, or_(Staff.is_active, Staff.id.in_(booked)))
                .order_by(Staff.id)
            )
        )
        hours = self._hours(org, staff, start, end)
        new_clients = self.session.scalar(
            select(func.count()).where(
                Client.organization_id == org.id, Client.created_at >= start, Client.created_at < end
            )
        )
        return Summary(
            start,
            end,
            sum(count for count, _, _ in booked.values()),
            sum((revenue for _, revenue, _ in booked.values()), Decimal(0)),
            new_clients or 0,
            [
                MasterLoad(member.id, member.name, count, booked_min, hours.get(member.id))
                for member in staff
                for count, _, booked_min in [booked.get(member.id, (0, 0, 0))]
            ],
        )

    def _hours(self, org: Organization, staff: list[Staff], start: datetime, end: datetime) -> dict[int, int]:
        """Master id → working minutes in the period; empty when Google cannot be read, so the page still opens."""
        try:
            days = self.calendars.hours_and_busy(org.id, staff, start, end)
        except (CalendarUnavailable, InvalidCredential) as error:
            log.warning("Analytics of organization %s without working hours: %s", org.id, error)
            return {}
        return {staff_id: minutes(hours, start, end) for staff_id, (hours, _) in days.items()}


def minutes(spans: list[Span], start: datetime, end: datetime) -> int:
    return sum(max(int((min(e, end) - max(s, start)).total_seconds()), 0) for s, e in spans) // 60
