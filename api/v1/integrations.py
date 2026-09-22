"""Integration API v1 endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from api.v1.dependencies import get_integration_service
from services.integrations.models import CalendarEvent
from services.integrations.service import IntegrationService
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page

router = APIRouter(prefix="/integrations", tags=["integrations"])


@router.get("/calendar-events", response_model=Page[CalendarEvent])
def list_calendar_events(
    organization_id: str | None = None,
    cursor: str | None = None,
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    service: IntegrationService = Depends(get_integration_service),
) -> Page[CalendarEvent]:
    return service.list_calendar_events(
        organization_id=organization_id, cursor=cursor, limit=limit
    )
