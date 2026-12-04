from datetime import timedelta
from operator import attrgetter
from typing import Literal

from fastapi import APIRouter
from pydantic import AwareDatetime
from sqlalchemy import select

from app.api.analytics_schemas import (
    AnalyticsCharts,
    AnalyticsKpi,
    AnalyticsScope,
    LocationsAnalytics,
    LocationStats,
    LocationTotals,
    ManagerName,
    ManagerStats,
    RevenueBucket,
    ServiceStats,
    StaffStats,
    StatusSlice,
)
from app.api.cabinet_schemas import Id
from app.api.deps import Access, AnalyticsDep, Director
from app.api.schemas import AnalyticsOut
from app.domain.entities import Location, User, manager_locations
from app.domain.errors import Forbidden
from app.domain.services.analytics import DateRange, Period, percent, report_range
from app.domain.services.cabinet_analytics import Totals, delta, groups, report_rows, totals

router = APIRouter(prefix="/analytics")


def report_scope(access: Access, location_id: int | None) -> tuple[list[int], list[int] | None]:
    if access.user.role == "master":
        raise Forbidden()
    ids = access.scoped_location_ids(location_id)
    return ids, None if access.user.role == "director" and location_id is None else ids


@router.get("")
def summary(
    access: Access, analytics: AnalyticsDep, period: Period = "day", location_id: Id | None = None
) -> AnalyticsOut:
    _, scope = report_scope(access, location_id)
    org = access.organization
    dates = report_range(period, analytics.now())
    result = analytics.summary(org, period, scope, dates)
    previous = analytics.revenue(org, dates.previous_start, dates.start, scope)
    return AnalyticsOut.model_validate(result).model_copy(
        update={
            "average_check": Totals(result.records, result.revenue).average_check,
            "delta_percent": delta(result.revenue, previous),
        }
    )


@router.get("/charts")
def charts(
    access: Access,
    analytics: AnalyticsDep,
    period: Period = "month",
    starts_at: AwareDatetime | None = None,
    ends_at: AwareDatetime | None = None,
    location_id: Id | None = None,
) -> AnalyticsCharts:
    ids, scope = report_scope(access, location_id)
    org = access.organization
    dates = report_range(period, analytics.now(), starts_at, ends_at)
    rows = report_rows(analytics, org, dates, scope)
    current = totals(rows)
    previous = analytics.revenue(org, dates.previous_start, dates.start, scope)
    summary = analytics.summary(org, period, scope, dates)
    daily = groups(rows, attrgetter("day"))
    revenue_series = []
    day = dates.start.date()
    last_day = (dates.end - timedelta(microseconds=1)).date()
    while day <= last_day:
        value = totals(daily.get(day, ()))
        revenue_series.append(RevenueBucket(bucket=day, revenue=value.revenue, records=value.records))
        if day == last_day:
            break
        day += timedelta(days=1)

    confirmed = sum(row.confirmed for row in rows)
    statuses = [
        StatusSlice(status=status, count=count, pct=round(100 * count / current.records, 1))
        for status, count in (("pending", current.records - confirmed), ("confirmed", confirmed))
        if count
    ]
    services = []
    for (service_id, title), members in groups(rows, attrgetter("service_id", "service_title")).items():
        value = totals(members)
        services.append(ServiceStats(service_id=service_id, title=title, records=value.records, revenue=value.revenue))
    staff = []
    loads = {master.staff_id: master.load for master in summary.staff}
    for (staff_id, name), members in groups(rows, attrgetter("staff_id", "staff_name")).items():
        value = totals(members)
        staff.append(
            StaffStats(
                staff_id=staff_id, name=name, records=value.records, revenue=value.revenue, load_pct=loads.get(staff_id)
            )
        )
    return AnalyticsCharts(
        scope=AnalyticsScope(role=access.user.role, location_ids=ids),
        kpi=AnalyticsKpi(
            revenue=current.revenue,
            revenue_delta_pct=delta(current.revenue, previous),
            records_total=current.records,
            average_check=current.average_check,
            load_pct=summary.load,
        ),
        revenue_series=revenue_series,
        statuses_pie=statuses,
        top_services=sorted(services, key=lambda service: (-service.records, service.service_id))[:10],
        top_staff=sorted(staff, key=lambda master: (-master.records, master.staff_id))[:10],
    )


@router.get("/locations")
def locations(
    access: Director,
    analytics: AnalyticsDep,
    period: Period = "month",
    starts_at: AwareDatetime | None = None,
    ends_at: AwareDatetime | None = None,
    sort_by: Literal["revenue", "records", "load_pct"] = "revenue",
) -> LocationsAnalytics:
    locations = access.locations()
    ids = [location.id for location in locations]
    org = access.organization
    dates = report_range(period, analytics.now(), starts_at, ends_at)
    rows = report_rows(analytics, org, dates, ids)
    previous_dates = DateRange(dates.previous_start, dates.start, dates.previous_start)
    previous = report_rows(analytics, org, previous_dates, ids)
    current_total = totals(rows)
    current_by_location = groups(rows, attrgetter("location_id"))
    previous_by_location = groups(previous, attrgetter("location_id"))

    managers_query = (
        select(manager_locations.c.location_id, User.id, User.first_name, User.last_name)
        .join_from(manager_locations, User)
        .join_from(manager_locations, Location)
        .where(
            User.member_organization_id == org.id,
            User.role == "manager",
            User.is_active,
            Location.organization_id == org.id,
            Location.is_active,
        )
        .order_by(User.id)
    )
    managers: dict[int, list[ManagerName]] = {}
    for location_id, user_id, first_name, last_name in access.session.execute(managers_query):
        managers.setdefault(location_id, []).append(ManagerName(user_id=user_id, full_name=f"{first_name} {last_name}"))

    summary = analytics.summary(org, period, ids, dates)
    assignments = analytics.active_assignments(org.id)
    minutes_by_location: dict[int, dict[int, int]] = {}
    for staff in summary.staff:
        assigned = assignments.get(staff.staff_id, set())
        if len(assigned) == 1 and staff.working_min:
            location_id = next(iter(assigned))
            minutes_by_location.setdefault(location_id, {})[staff.staff_id] = staff.working_min

    result = []
    for location in locations:
        current_rows = current_by_location.get(location.id, [])
        current = totals(current_rows)
        previous_total = totals(previous_by_location.get(location.id, ()))
        working = minutes_by_location.get(location.id, {})
        booked = sum((row.booked_seconds for row in current_rows if row.staff_id in working), 0)
        by_service = groups(current_rows, attrgetter("service_id", "service_title"))
        top_service = min(by_service, key=lambda service: (-totals(by_service[service]).records, service), default=None)
        result.append(
            LocationStats(
                location_id=location.id,
                name=location.name,
                revenue=current.revenue,
                revenue_share_pct=round(float(100 * current.revenue / current_total.revenue), 1)
                if current_total.revenue
                else None,
                revenue_delta_pct=delta(current.revenue, previous_total.revenue),
                records=current.records,
                load_pct=percent(int(booked) // 60, sum(working.values())),
                average_check=current.average_check,
                top_service=top_service[1] if top_service else None,
                managers=managers.get(location.id, []),
            )
        )
    result.sort(key=lambda row: (getattr(row, sort_by) is None, -(getattr(row, sort_by) or 0), row.location_id))
    loads = [item.load_pct for item in result if item.load_pct is not None]
    return LocationsAnalytics(
        totals=LocationTotals(
            locations_count=len(result),
            revenue=current_total.revenue,
            records=current_total.records,
            average_load_pct=round(sum(loads) / len(loads)) if loads else None,
        ),
        locations=result,
    )


@router.get("/managers")
def managers(
    access: Director,
    analytics: AnalyticsDep,
    period: Period = "month",
    location_id: Id | None = None,
) -> list[ManagerStats]:
    ids = access.scoped_location_ids(location_id)
    dates = report_range(period, analytics.now())
    rows = report_rows(analytics, access.organization, dates, ids)
    by_location = groups(rows, attrgetter("location_id"))
    assignments = (
        select(User.id, User.first_name, User.last_name, manager_locations.c.location_id)
        .outerjoin(manager_locations)
        .where(User.role == "manager", User.member_organization_id == access.organization.id, User.is_active)
        .order_by(User.id, manager_locations.c.location_id)
    )
    managers: dict[int, tuple[str, list[int]]] = {}
    for user_id, first_name, last_name, assigned_id in access.session.execute(assignments):
        _, manager_ids = managers.setdefault(user_id, (f"{first_name} {last_name}", []))
        if assigned_id in ids:
            manager_ids.append(assigned_id)
    result = []
    for user_id, (name, manager_ids) in managers.items():
        if location_id is not None and not manager_ids:
            continue
        value = totals(row for id_ in manager_ids for row in by_location.get(id_, ()))
        result.append(
            ManagerStats(
                user_id=user_id,
                full_name=name,
                location_ids=manager_ids,
                records=value.records,
                revenue=value.revenue,
                average_check=value.average_check,
            )
        )
    return sorted(result, key=lambda manager: (-manager.revenue, manager.user_id))
