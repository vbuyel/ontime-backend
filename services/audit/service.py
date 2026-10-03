"""Audit domain service."""
from __future__ import annotations

import uuid

from services.pagination import DEFAULT_LIMIT, Page
from services.shared.events import DomainEvent, event_key

from .models import AuditEntry
from .protocols import AuditStore


class AuditService:
    def __init__(self, store: AuditStore) -> None:
        self._store = store

    def handle(self, event: DomainEvent) -> None:
        org_id_raw = event.data.get("organization_id")
        org_id = uuid.UUID(org_id_raw) if org_id_raw else None

        self._store.add(
            entry_id=event_key(event),
            event_name=event.name,
            data=dict(event.data),
            occurred_at=event.occurred_at,
            organization_id=org_id,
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
        return Page(
            items=[
                AuditEntry(
                    id=str(r["id"]),
                    event=r["event"],
                    data=r["data"],
                    occurred_at=r["occurred_at"],
                    organization_id=str(r["organization_id"]) if r.get("organization_id") else None,
                )
                for r in items
            ],
            next_cursor=next_cursor,
            limit=limit,
        )
