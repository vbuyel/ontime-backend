"""Notification domain service."""
from __future__ import annotations

import uuid

from services.pagination import DEFAULT_LIMIT, Page
from services.shared.events import DomainEvent
from .models import Notification
from .protocols import NotificationStore


class NotificationService:
    def __init__(self, store: NotificationStore) -> None:
        self._store = store

    def handle(self, event: DomainEvent) -> None:
        booking_id = uuid.UUID(event.data["booking_id"])
        org_id_raw = event.data.get("organization_id")
        org_id = uuid.UUID(org_id_raw) if org_id_raw else uuid.UUID(int=0)

        self._store.add(
            notification_id=uuid.uuid4(),
            organization_id=org_id,
            booking_id=booking_id,
            kind=event.name,
            occurred_at=event.occurred_at,
        )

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
        return Page(
            items=[
                Notification(
                    id=str(r["id"]),
                    booking_id=str(r["booking_id"]),
                    organization_id=str(r["organization_id"]) if r.get("organization_id") else None,
                    kind=r["kind"],
                    created_at=r["created_at"],
                )
                for r in items
            ],
            next_cursor=next_cursor,
            limit=limit,
        )
