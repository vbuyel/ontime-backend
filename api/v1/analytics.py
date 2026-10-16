"""Organization Admin Analytics API v1 endpoints (admin only)."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query

from api.dependencies import get_analytics_service
from api.guards import ADMIN, require_role, tenant_id
from services.analytics.base import AbstractAnalyticsService
from services.analytics.models import BookingsReport, DashboardStats, RevenueReport
from services.auth.models import CurrentUser

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/dashboard", response_model=DashboardStats)
def get_admin_dashboard_stats(
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractAnalyticsService = Depends(get_analytics_service),
) -> DashboardStats:
    """KPIs in the organization's timezone: today's bookings, this month's revenue of
    completed visits, new clients this month and today's occupancy (booked / working time)."""
    return service.dashboard(tenant_id(user))


@router.get("/revenue", response_model=RevenueReport)
def get_revenue_analytics(
    month: str | None = Query(default=None, description="YYYY-MM (default: current month)"),
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractAnalyticsService = Depends(get_analytics_service),
) -> RevenueReport:
    """Revenue of ``completed`` visits of the month (price snapshots), per service and per day."""
    return service.revenue(tenant_id(user), month)


@router.get("/bookings", response_model=BookingsReport)
def get_bookings_analytics(
    from_date: date | None = Query(
        default=None, description="Start date (YYYY-MM-DD), default: 1st of the month"
    ),
    to_date: date | None = Query(
        default=None, description="End date inclusive (YYYY-MM-DD), default: today"
    ),
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractAnalyticsService = Depends(get_analytics_service),
) -> BookingsReport:
    """Booking counts per status (incl. ``no_show`` and ``expired``) for visits starting
    in the range."""
    return service.bookings(tenant_id(user), from_date, to_date)
