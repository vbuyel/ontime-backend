import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from app.domain.clock import MINSK
from app.domain.entities import Client, Location, Organization, Record, Service, Staff, staff_locations
from app.domain.errors import CalendarUnavailable, InvalidCredential, Unprocessable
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
class DateRange:
    start: datetime
    end: datetime
    previous_start: datetime


def report_range(
    period: Period, now: datetime, starts_at: datetime | None = None, ends_at: datetime | None = None
) -> DateRange:
    if starts_at is not None or ends_at is not None:
        if starts_at is None or ends_at is None:
            raise Unprocessable("Укажите обе границы периода")
        try:
            start, end = starts_at.astimezone(MINSK), ends_at.astimezone(MINSK)
            duration = end - start
            if not timedelta(0) < duration <= timedelta(days=366):
                raise Unprocessable("Период должен быть больше нуля и не превышать 366 дней")
            return DateRange(start, end, start - duration)
        except OverflowError as error:
            raise Unprocessable("Укажите даты в допустимом диапазоне") from error
    first, after = period_days(period, now.astimezone(MINSK).date())
    previous, _ = period_days(period, first - timedelta(days=1))
    return DateRange(*(datetime.combine(day, time(), MINSK) for day in (first, after, previous)))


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

    @staticmethod
    def records_in(
        query: Select, org_id: int, start: datetime, end: datetime, location_ids: list[int] | None = None
    ) -> Select:
        query = (
            query.select_from(Record)
            .join(Service)
            .where(Service.organization_id == org_id, Record.starts_at >= start, Record.starts_at < end)
        )
        if location_ids is not None:
            query = query.where(Record.location_id.in_(location_ids))
        return query

    def revenue(self, org: Organization, start: datetime, end: datetime, location_ids: list[int] | None) -> Decimal:
        query = self.records_in(select(func.sum(Service.price)), org.id, start, end, location_ids)
        return self.session.scalar(query) or Decimal(0)

    def summary(
        self, org: Organization, period: Period, location_ids: list[int] | None = None, dates: DateRange | None = None
    ) -> Summary:
        dates = dates or report_range(period, self.now())
        start, end = dates.start, dates.end
        query = self.records_in(
            select(
                Record.staff_id,
                func.count(),
                func.sum(Service.price),
                func.sum(func.extract("epoch", Record.ends_at - Record.starts_at)),
            ),
            org.id,
            start,
            end,
            location_ids,
        )
        booked = {
            staff_id: (count, revenue, int(seconds) // 60)
            for staff_id, count, revenue, seconds in self.session.execute(query.group_by(Record.staff_id))
        }
        staff_query = select(Staff).where(Staff.organization_id == org.id, or_(Staff.is_active, Staff.id.in_(booked)))
        clients = select(func.count()).where(
            Client.organization_id == org.id, Client.created_at >= start, Client.created_at < end
        )
        available = None
        if location_ids is not None:
            assignments = self.active_assignments(org.id)
            scoped = {id_ for id_, ids in assignments.items() if ids.intersection(location_ids)}
            available = {id_ for id_, ids in assignments.items() if ids.issubset(location_ids)}
            staff_query = staff_query.where(Staff.id.in_(scoped.union(booked)))
            clients = clients.where(
                select(Record.id).where(Record.client_id == Client.id, Record.location_id.in_(location_ids)).exists()
            )
        staff = list(self.session.scalars(staff_query.order_by(Staff.id)))
        hours = self._hours(org, [m for m in staff if available is None or m.id in available], start, end)
        return Summary(
            start,
            end,
            sum(count for count, _, _ in booked.values()),
            sum((revenue for _, revenue, _ in booked.values()), Decimal(0)),
            self.session.scalar(clients) or 0,
            [
                MasterLoad(member.id, member.name, count, booked_min, hours.get(member.id))
                for member in staff
                for count, _, booked_min in [booked.get(member.id, (0, 0, 0))]
            ],
        )

    def active_assignments(self, org_id: int) -> dict[int, set[int]]:
        query = (
            select(staff_locations.c.staff_id, Location.id)
            .join_from(staff_locations, Location)
            .join_from(staff_locations, Staff)
            .where(Location.organization_id == org_id, Location.is_active, Staff.organization_id == org_id)
        )
        assignments: dict[int, set[int]] = {}
        for staff_id, location_id in self.session.execute(query):
            assignments.setdefault(staff_id, set()).add(location_id)
        return assignments

    def _hours(self, org: Organization, staff: list[Staff], start: datetime, end: datetime) -> dict[int, int]:
        """Master id → working minutes in the period; empty when Google cannot be read, so the page still opens."""
        if not staff:
            return {}
        try:
            days = self.calendars.hours_and_busy(org.id, staff, start, end)
        except (CalendarUnavailable, InvalidCredential) as error:
            log.warning("Analytics of organization %s without working hours: %s", org.id, error)
            return {}
        return {staff_id: minutes(hours, start, end) for staff_id, (hours, _) in days.items()}


def minutes(spans: list[Span], start: datetime, end: datetime) -> int:
    return sum(max(int((min(e, end) - max(s, start)).total_seconds()), 0) for s, e in spans) // 60
