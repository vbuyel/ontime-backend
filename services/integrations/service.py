"""Calendar-sync log: every booking event is recorded for the integrations page."""
from __future__ import annotations

import uuid

from services.bookings.events import BOOKING_EVENTS
from services.integrations.base import AbstractIntegrationService
from services.pagination import DEFAULT_LIMIT, Page
from services.shared.events import DomainEvent, event_key

from .models import CalendarEvent
from .records import CalendarSyncRecord
from .repository import AbstractCalendarSyncRepository


class IntegrationService(AbstractIntegrationService):
    """In-process adapter that records calendar sync events to the DB."""

    events = BOOKING_EVENTS

    def __init__(self, store: AbstractCalendarSyncRepository) -> None:
        self._store = store

    def handle(self, event: DomainEvent) -> None:
        org_id_raw = event.data.get("organization_id")
        self._store.add(
            CalendarSyncRecord(
                id=event_key(event),
                booking_id=uuid.UUID(event.data["booking_id"]),
                organization_id=uuid.UUID(org_id_raw) if org_id_raw else uuid.UUID(int=0),
                action=event.name,
                synced_at=event.occurred_at,
            )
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
        events = [CalendarEvent(**r.to_api_dict()) for r in items]
        return Page(items=events, next_cursor=next_cursor, limit=limit)
