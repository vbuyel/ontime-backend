"""Organization Admin Analytics API v1 endpoints."""
from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from api.guards import ADMIN, require_role
from services.auth.models import CurrentUser

router = APIRouter(prefix="/analytics", tags=["analytics"])


class DashboardStatsResponse(BaseModel):
    """
    Organization admin KPI metrics summary.
    Includes:
    - Записи сегодня (today_bookings)
    - Выручка за месяц (monthly_revenue)
    - Новые клиенты (new_customers)
    """
    today_bookings: int
    monthly_revenue: Decimal
    currency: str = "USD"
    new_customers: int
    occupancy_rate: float


class RevenueAnalyticsResponse(BaseModel):
    total_revenue: Decimal
    currency: str = "USD"
    breakdown_by_service: list[dict]
    breakdown_by_day: list[dict]


class BookingsAnalyticsResponse(BaseModel):
    total_bookings: int
    completed_bookings: int
    cancelled_bookings: int
    no_show_bookings: int


@router.get("/dashboard", response_model=DashboardStatsResponse)
def get_admin_dashboard_stats(
    user: CurrentUser = Depends(require_role(ADMIN)),
) -> DashboardStatsResponse:
    """
    Retrieve admin dashboard KPIs:
    - Записи сегодня (Today's bookings)
    - Выручка за месяц (Monthly revenue)
    - Новые клиенты (New customers count)

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")


@router.get("/revenue", response_model=RevenueAnalyticsResponse)
def get_revenue_analytics(
    month: str | None = Query(default=None, description="YYYY-MM"),
    user: CurrentUser = Depends(require_role(ADMIN)),
) -> RevenueAnalyticsResponse:
    """
    Retrieve monthly revenue breakdown for organization admin.

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")


@router.get("/bookings", response_model=BookingsAnalyticsResponse)
def get_bookings_analytics(
    from_date: str | None = Query(default=None, description="Start date (YYYY-MM-DD)"),
    to_date: str | None = Query(default=None, description="End date (YYYY-MM-DD)"),
    user: CurrentUser = Depends(require_role(ADMIN)),
) -> BookingsAnalyticsResponse:
    """
    Retrieve booking volume and conversion trends for organization admin.

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")
