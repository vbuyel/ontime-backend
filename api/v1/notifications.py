"""Notification API v1 endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from api.dependencies import get_notification_service, get_viber_service
from api.guards import ADMIN, CUSTOMER, require_role, tenant_id
from services.auth.models import CurrentUser
from services.exceptions import PermissionDeniedError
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


class NotificationPreferences(BaseModel):
    email_enabled: bool = True
    viber_enabled: bool = True


class NotificationPreferencesOut(NotificationPreferences):
    viber_linked: bool


def _customer_id(user: CurrentUser) -> str:
    if user.customer_id is None:
        raise PermissionDeniedError("Insufficient permissions")
    return user.customer_id


@router.get("/preferences", response_model=NotificationPreferencesOut)
def get_preferences(
    user: CurrentUser = Depends(require_role(CUSTOMER)),
    viber=Depends(get_viber_service),
) -> dict:
    return viber.preferences(_customer_id(user))


@router.put("/preferences", response_model=NotificationPreferencesOut)
def put_preferences(
    data: NotificationPreferences,
    user: CurrentUser = Depends(require_role(CUSTOMER)),
    viber=Depends(get_viber_service),
) -> dict:
    """Channel consent: which channels may be used for notifications."""
    viber.set_preferences(_customer_id(user), data.email_enabled, data.viber_enabled)
    return viber.preferences(_customer_id(user))


@router.post("/viber/link")
def viber_link(
    user: CurrentUser = Depends(require_role(CUSTOMER)),
    viber=Depends(get_viber_service),
) -> dict[str, str]:
    """A one-time Viber deep link; opening it in Viber subscribes the account to the bot."""
    return viber.link_url(_customer_id(user))
