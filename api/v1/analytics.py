"""Organization Admin Analytics API v1 endpoints."""
from __future__ import annotations

from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

router = APIRouter(prefix="/analytics", tags=["analytics"])
security = HTTPBearer(auto_error=False)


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
    organization_id: Optional[str] = Query(default=None, description="Organization ID"),
    credentials: HTTPAuthorizationCredentials = Depends(security),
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
    organization_id: Optional[str] = Query(default=None, description="Organization ID"),
    month: Optional[str] = Query(default=None, description="YYYY-MM"),
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> RevenueAnalyticsResponse:
    """
    Retrieve monthly revenue breakdown for organization admin.

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")


@router.get("/bookings", response_model=BookingsAnalyticsResponse)
def get_bookings_analytics(
    organization_id: Optional[str] = Query(default=None, description="Organization ID"),
    from_date: Optional[str] = Query(default=None, description="Start date (YYYY-MM-DD)"),
    to_date: Optional[str] = Query(default=None, description="End date (YYYY-MM-DD)"),
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> BookingsAnalyticsResponse:
    """
    Retrieve booking volume and conversion trends for organization admin.

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")
