"""Notification API v1 endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel

from api.dependencies import get_messaging_service, get_notification_service
from api.guards import ADMIN, CUSTOMER, STAFF, require_role, tenant_id
from services.auth.models import CurrentUser
from services.messaging.base import AbstractMessagingService
from services.notifications.base import AbstractNotificationService
from services.notifications.models import Notification
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page

router = APIRouter(prefix="/notifications", tags=["notifications"])

# Every signed-in user has notification settings: clients, masters and owners.
ANY_USER = require_role(ADMIN, STAFF, CUSTOMER)


@router.get("", response_model=Page[Notification])
def list_notifications(
    cursor: str | None = None,
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractNotificationService = Depends(get_notification_service),
) -> Page[Notification]:
    return service.list_all(
        organization_id=tenant_id(user), cursor=cursor, limit=limit
    )


class NotificationPreferences(BaseModel):
    email_enabled: bool = True
    telegram_enabled: bool = True
    # Minutes before a visit (any of 4320, 1440, 720, 180, 60; up to 3). Omit to keep.
    reminder_leads: list[int] | None = None


class NotificationPreferencesOut(NotificationPreferences):
    telegram_linked: bool
    reminder_leads: list[int]


class TelegramLink(BaseModel):
    deep_link: str
    expires_in: str


@router.get("/preferences", response_model=NotificationPreferencesOut)
def get_preferences(
    user: CurrentUser = Depends(ANY_USER),
    messaging: AbstractMessagingService = Depends(get_messaging_service),
) -> dict:
    return messaging.preferences(user.id)


@router.put("/preferences", response_model=NotificationPreferencesOut)
def put_preferences(
    data: NotificationPreferences,
    user: CurrentUser = Depends(ANY_USER),
    messaging: AbstractMessagingService = Depends(get_messaging_service),
) -> dict:
    """Channel consent. Telegram is only used once a chat has been linked."""
    messaging.set_preferences(
        user.id, data.email_enabled, data.telegram_enabled, data.reminder_leads
    )
    return messaging.preferences(user.id)


@router.post("/telegram/link", response_model=TelegramLink)
def telegram_link(
    user: CurrentUser = Depends(ANY_USER),
    messaging: AbstractMessagingService = Depends(get_messaging_service),
) -> dict[str, str]:
    """A one-time deep link; opening it in Telegram connects that chat to this account."""
    return messaging.link_url(user.id)


@router.delete("/telegram/link", status_code=204)
def telegram_unlink(
    user: CurrentUser = Depends(ANY_USER),
    messaging: AbstractMessagingService = Depends(get_messaging_service),
) -> Response:
    messaging.unlink(user.id)
    return Response(status_code=204)
