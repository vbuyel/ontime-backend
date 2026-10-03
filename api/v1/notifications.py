"""Notification API v1 endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from api.dependencies import get_notification_service
from api.guards import ADMIN, require_role, tenant_id
from services.auth.models import CurrentUser
from services.notifications.models import Notification
from services.notifications.service import NotificationService
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("", response_model=Page[Notification])
def list_notifications(
    cursor: str | None = None,
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: NotificationService = Depends(get_notification_service),
) -> Page[Notification]:
    return service.list_all(
        organization_id=tenant_id(user), cursor=cursor, limit=limit
    )
