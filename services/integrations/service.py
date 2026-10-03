"""Integration domain service."""
from __future__ import annotations

import uuid

from services.pagination import DEFAULT_LIMIT, Page
from services.shared.events import DomainEvent, event_key

from .models import CalendarEvent
from .protocols import CalendarSyncStore


class IntegrationService:
    """In-process adapter that records calendar sync events to the DB."""

    def __init__(self, store: CalendarSyncStore) -> None:
        self._store = store

    def handle(self, event: DomainEvent) -> None:
        booking_id = uuid.UUID(event.data["booking_id"])
        org_id_raw = event.data.get("organization_id")
        org_id = uuid.UUID(org_id_raw) if org_id_raw else uuid.UUID(int=0)

        self._store.add(
            sync_id=event_key(event),
            booking_id=booking_id,
            organization_id=org_id,
            action=event.name,
            synced_at=event.occurred_at,
        )

    def list_calendar_events(
        self,
        organization_id: str | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> Page[CalendarEvent]:
        org_uuid = uuid.UUID(organization_id) if organization_id else None
        items, next_cursor = self._store.list_all(
            organization_id=org_uuid, cursor=cursor, limit=limit
        )
        return Page(
            items=[
                CalendarEvent(
                    id=str(r["id"]),
                    booking_id=str(r["booking_id"]),
                    organization_id=str(r["organization_id"]) if r.get("organization_id") else None,
                    action=r["action"],
                    synced_at=r["synced_at"],
                )
                for r in items
            ],
            next_cursor=next_cursor,
            limit=limit,
        )
