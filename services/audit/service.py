"""Audit domain service: every booking event and organization deletion is recorded."""
from __future__ import annotations

import uuid

from services.audit.base import AbstractAuditService
from services.bookings.events import BOOKING_EVENTS
from services.pagination import DEFAULT_LIMIT, Page
from services.shared.events import DomainEvent, event_key

from .models import AuditEntry
from .records import AuditRecord
from .repository import AbstractAuditRepository


class AuditService(AbstractAuditService):
    events = (*BOOKING_EVENTS, "organization.deleted")

    def __init__(self, store: AbstractAuditRepository) -> None:
        self._store = store

    def handle(self, event: DomainEvent) -> None:
        org_id_raw = event.data.get("organization_id")
        self._store.add(
            AuditRecord(
                id=event_key(event),
                event=event.name,
                data=dict(event.data),
                occurred_at=event.occurred_at,
                organization_id=uuid.UUID(org_id_raw) if org_id_raw else None,
            )
        )

    def list_all(
        self,
        organization_id: str | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> Page[AuditEntry]:
        org_uuid = uuid.UUID(organization_id) if organization_id else None
        items, next_cursor = self._store.list_all(
            organization_id=org_uuid, cursor=cursor, limit=limit
        )
        entries = [AuditEntry(**r.to_api_dict()) for r in items]
        return Page(items=entries, next_cursor=next_cursor, limit=limit)
