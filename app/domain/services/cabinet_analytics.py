from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import Date, func, select

from app.domain.entities import Organization, Record, Service, Staff
from app.domain.services.analytics import AnalyticsService, DateRange

ZERO = Decimal("0.00")


@dataclass(frozen=True)
class ReportRow:
    day: date
    location_id: int | None
    staff_id: int
    staff_name: str
    service_id: int
    service_title: str
    records: int
    confirmed: int
    revenue: Decimal
    booked_seconds: Decimal


@dataclass(frozen=True)
class Totals:
    records: int
    revenue: Decimal

    @property
    def average_check(self) -> Decimal | None:
        return (self.revenue / self.records).quantize(ZERO) if self.records else None


def totals(rows: Iterable[ReportRow]) -> Totals:
    count = 0
    revenue = ZERO
    for row in rows:
        count += row.records
        revenue += row.revenue
    return Totals(count, revenue)


def groups[K](rows: Iterable[ReportRow], key: Callable[[ReportRow], K]) -> dict[K, list[ReportRow]]:
    grouped: dict[K, list[ReportRow]] = {}
    for row in rows:
        grouped.setdefault(key(row), []).append(row)
    return grouped


def delta(current: Decimal, previous: Decimal) -> float | None:
    return round(float(100 * (current - previous) / previous), 1) if previous else None


def report_rows(
    analytics: AnalyticsService, org: Organization, dates: DateRange, location_ids: list[int] | None
) -> list[ReportRow]:
    day = func.timezone("Europe/Minsk", Record.starts_at).cast(Date)
    dimensions = (day, Record.location_id, Record.staff_id, Staff.name, Record.service_id, Service.title)
    query = analytics.records_in(
        select(
            *dimensions,
            func.count(),
            func.count(Record.confirmed_at),
            func.sum(Service.price),
            func.sum(func.extract("epoch", Record.ends_at - Record.starts_at)),
        ),
        org.id,
        dates.start,
        dates.end,
        location_ids,
    ).join(Staff, Staff.id == Record.staff_id)
    return [ReportRow(*row) for row in analytics.session.execute(query.group_by(*dimensions))]
