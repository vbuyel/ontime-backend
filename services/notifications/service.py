"""The organization's notification log (read side of the notification domain).

Nothing here talks to SMTP or Telegram. Messages are *queued* as rows in
``notifications`` (``MessageQueue``) and sent by the worker (``NotificationDispatcher``)
with retries and a dead-letter state, so a slow or dead provider never affects the API.
"""
from __future__ import annotations

import uuid

from services.pagination import DEFAULT_LIMIT, Page

from .base import AbstractNotificationService
from .models import Notification
from .records import NotificationRecord
from .repository import AbstractNotificationRepository


class NotificationService(AbstractNotificationService):
    def __init__(self, store: AbstractNotificationRepository) -> None:
        self._store = store

    def list_all(
        self,
        organization_id: str | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> Page[Notification]:
        org_uuid = uuid.UUID(organization_id) if organization_id else None
        items, next_cursor = self._store.list_all(
            organization_id=org_uuid, cursor=cursor, limit=limit
        )
        return Page(items=[_to_model(r) for r in items], next_cursor=next_cursor, limit=limit)


def _to_model(r: NotificationRecord) -> Notification:
    return Notification(
        id=str(r.id),
        booking_id=str(r.booking_id) if r.booking_id else None,
        organization_id=str(r.organization_id) if r.organization_id else None,
        kind=r.kind,
        channel=r.channel,
        status=r.status,
        created_at=r.created_at,
    )
