"""Integration API v1 endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import RedirectResponse

from api.dependencies import get_google_service, get_integration_service
from api.guards import ADMIN, STAFF, require_role, tenant_id
from core.config import settings
from services.auth.models import CurrentUser
from services.integrations.base import AbstractIntegrationService
from services.integrations.google_base import AbstractGoogleCalendarService
from services.integrations.models import CalendarEvent
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page

router = APIRouter(prefix="/integrations", tags=["integrations"])


@router.get("/calendar-events", response_model=Page[CalendarEvent])
def list_calendar_events(
    cursor: str | None = None,
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractIntegrationService = Depends(get_integration_service),
) -> Page[CalendarEvent]:
    return service.list_calendar_events(
        organization_id=tenant_id(user), cursor=cursor, limit=limit
    )


# --- Google Calendar -----------------------------------------------------------------
@router.get("/google/connect")
def google_connect(
    user: CurrentUser = Depends(require_role(ADMIN, STAFF)),
    google: AbstractGoogleCalendarService = Depends(get_google_service),
) -> dict[str, str]:
    """Returns the Google consent URL. An admin connects the business calendar (all masters),
    a master connects their own."""
    return {"url": google.connect_url(user.id, user.role)}


@router.get("/google/callback", include_in_schema=False)
def google_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    google: AbstractGoogleCalendarService = Depends(get_google_service),
) -> RedirectResponse:
    target = f"{settings.frontend_url}/settings?tab=calendar"
    if error or not code or not state:
        return RedirectResponse(f"{target}&google=denied", status_code=303)
    google.complete(code, state)
    return RedirectResponse(f"{target}&google=connected", status_code=303)


@router.get("/google/status")
def google_status(
    user: CurrentUser = Depends(require_role(ADMIN, STAFF)),
    google: AbstractGoogleCalendarService = Depends(get_google_service),
) -> dict:
    return google.status(user.id)


@router.delete("/google", status_code=204)
def google_disconnect(
    user: CurrentUser = Depends(require_role(ADMIN, STAFF)),
    google: AbstractGoogleCalendarService = Depends(get_google_service),
) -> None:
    google.disconnect(user.id)
