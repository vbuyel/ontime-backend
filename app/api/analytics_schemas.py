from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel

from app.domain.entities import UserRole


class AnalyticsScope(BaseModel):
    role: UserRole
    location_ids: list[int]


class AnalyticsKpi(BaseModel):
    revenue: Decimal
    revenue_delta_pct: float | None
    records_total: int
    records_completed: int | None = None
    records_cancelled: int | None = None
    records_no_show: int | None = None
    average_check: Decimal | None
    load_pct: int | None


class RevenueBucket(BaseModel):
    bucket: date
    revenue: Decimal
    records: int


class StatusSlice(BaseModel):
    status: Literal["pending", "confirmed"]
    count: int
    pct: float


class ServiceStats(BaseModel):
    service_id: int
    title: str
    records: int
    revenue: Decimal


class StaffStats(BaseModel):
    staff_id: int
    name: str
    records: int
    revenue: Decimal
    load_pct: int | None


class AnalyticsCharts(BaseModel):
    scope: AnalyticsScope
    kpi: AnalyticsKpi
    revenue_series: list[RevenueBucket]
    statuses_pie: list[StatusSlice]
    top_services: list[ServiceStats]
    top_staff: list[StaffStats]


class LocationTotals(BaseModel):
    locations_count: int
    revenue: Decimal
    records: int
    average_load_pct: int | None


class ManagerName(BaseModel):
    user_id: int
    full_name: str


class LocationStats(BaseModel):
    location_id: int
    name: str
    revenue: Decimal
    revenue_share_pct: float | None
    revenue_delta_pct: float | None
    records: int
    load_pct: int | None
    average_check: Decimal | None
    cancellation_rate: float | None = None
    top_service: str | None
    managers: list[ManagerName]


class LocationsAnalytics(BaseModel):
    totals: LocationTotals
    locations: list[LocationStats]


class ManagerStats(ManagerName):
    location_ids: list[int]
    records: int
    revenue: Decimal
    average_check: Decimal | None
