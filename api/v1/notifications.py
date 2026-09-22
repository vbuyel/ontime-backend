"""Notification API v1 endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from api.v1.dependencies import get_notification_service
from services.notifications.models import Notification
from services.notifications.service import NotificationService
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("", response_model=Page[Notification])
def list_notifications(
    organization_id: str | None = None,
    cursor: str | None = None,
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    service: NotificationService = Depends(get_notification_service),
) -> Page[Notification]:
    return service.list_all(
        organization_id=organization_id, cursor=cursor, limit=limit
    )
