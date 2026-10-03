"""Integration API v1 endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from api.dependencies import get_integration_service
from api.guards import ADMIN, require_role, tenant_id
from services.auth.models import CurrentUser
from services.integrations.models import CalendarEvent
from services.integrations.service import IntegrationService
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page

router = APIRouter(prefix="/integrations", tags=["integrations"])


@router.get("/calendar-events", response_model=Page[CalendarEvent])
def list_calendar_events(
    cursor: str | None = None,
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: IntegrationService = Depends(get_integration_service),
) -> Page[CalendarEvent]:
    return service.list_calendar_events(
        organization_id=tenant_id(user), cursor=cursor, limit=limit
    )
