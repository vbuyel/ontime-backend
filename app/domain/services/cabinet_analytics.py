from decimal import Decimal

from sqlalchemy import Date, func, select

from app.domain._analytics import Report
from app.domain.entities import Organization, Record, Service, Staff
from app.domain.services.analytics import AnalyticsService, DateRange


def cents(amount: Decimal) -> int:
    """Prices in PostgreSQL have two decimal places. Keep them exact across the C++ boundary."""
    return int(amount.scaleb(2))


def report(analytics: AnalyticsService, org: Organization, dates: DateRange, location_ids: list[int] | None) -> Report:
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
    result = Report()
    for date, location, staff, name, service, title, count, confirmed, revenue, seconds in analytics.session.execute(
        query.group_by(*dimensions)
    ):
        result.add(
            date.toordinal(),
            location,
            (staff, name),
            (service, title),
            count,
            confirmed,
            cents(revenue),
            int(seconds * 1_000_000),
        )
    return result
