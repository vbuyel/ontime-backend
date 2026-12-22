from datetime import timedelta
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
from app.domain._analytics import Totals
from app.domain.entities import Location, User, manager_locations
from app.domain.errors import Forbidden
from app.domain.services.analytics import DateRange, Period, report_range
from app.domain.services.cabinet_analytics import cents, report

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
    value = Totals(result.records, cents(result.revenue))
    return AnalyticsOut.model_validate(result).model_copy(
        update={
            "average_check": value.average_check,
            "delta_percent": value.change(cents(previous)),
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
    data = report(analytics, org, dates, scope)
    current = data.total
    previous = analytics.revenue(org, dates.previous_start, dates.start, scope)
    summary = analytics.summary(org, period, scope, dates)
    first = dates.start.date()
    last = (dates.end - timedelta(microseconds=1)).date()
    daily = data.daily(first.toordinal(), last.toordinal())
    loads = {master.staff_id: master.load for master in summary.staff}
    return AnalyticsCharts(
        scope=AnalyticsScope(role=access.user.role, location_ids=ids),
        kpi=AnalyticsKpi(
            revenue=current.revenue,
            revenue_delta_pct=current.change(cents(previous)),
            records_total=current.records,
            average_check=current.average_check,
            load_pct=summary.load,
        ),
        revenue_series=[
            RevenueBucket(bucket=first + timedelta(days=i), revenue=value.revenue, records=value.records)
            for i, value in enumerate(daily)
        ],
        statuses_pie=[StatusSlice(status=status, count=n, pct=pct) for status, n, pct in data.statuses()],
        top_services=[
            ServiceStats(service_id=id_, title=title, records=value.records, revenue=value.revenue)
            for (id_, title), value in data.top_services()
        ],
        top_staff=[
            StaffStats(staff_id=id_, name=name, records=value.records, revenue=value.revenue, load_pct=loads.get(id_))
            for (id_, name), value in data.top_staff()
        ],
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
    data = report(analytics, org, dates, ids)
    previous_dates = DateRange(dates.previous_start, dates.start, dates.previous_start)
    previous = report(analytics, org, previous_dates, ids)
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

    names = {location.id: location.name for location in locations}
    results = data.locations(ids, previous, minutes_by_location, sort_by)
    return LocationsAnalytics(
        totals=LocationTotals(
            locations_count=len(ids),
            revenue=data.total.revenue,
            records=data.total.records,
            average_load_pct=results.average_load,
        ),
        locations=[
            LocationStats(
                location_id=row.id,
                name=names[row.id],
                revenue=row.total.revenue,
                revenue_share_pct=row.share,
                revenue_delta_pct=row.change,
                records=row.total.records,
                load_pct=row.load,
                average_check=row.total.average_check,
                top_service=row.top_service,
                managers=managers.get(row.id, []),
            )
            for row in results.rows
        ],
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
    data = report(analytics, access.organization, dates, ids)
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
    selected = {id_: sites for id_, (_, sites) in managers.items() if location_id is None or sites}
    return [
        ManagerStats(
            user_id=id_,
            full_name=managers[id_][0],
            location_ids=selected[id_],
            records=value.records,
            revenue=value.revenue,
            average_check=value.average_check,
        )
        for id_, value in data.managers({key: set(ids_) for key, ids_ in selected.items()})
    ]
