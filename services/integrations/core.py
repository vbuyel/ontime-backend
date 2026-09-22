"""
Integrations service — isolates external calendar sync adapters.

Persists a CalendarSync record for every booking event received,
acting as the durable record of what was synced to external providers.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Protocol

from fastapi import APIRouter, Query
from pydantic import BaseModel

from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page
from services.shared import DomainEvent


# ---------------------------------------------------------------------------
# Domain models
# ---------------------------------------------------------------------------


class CalendarEvent(BaseModel):
    id: str
    booking_id: str
    organization_id: str | None
    action: str
    synced_at: datetime


# ---------------------------------------------------------------------------
# Storage protocol
# ---------------------------------------------------------------------------


class CalendarSyncStore(Protocol):
    def add(
        self,
        sync_id: uuid.UUID,
        booking_id: uuid.UUID,
        organization_id: uuid.UUID,
        action: str,
        synced_at: datetime,
    ) -> dict: ...

    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]: ...


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class IntegrationService:
    """In-process adapter that records calendar sync events to the DB."""

    def __init__(self, store: CalendarSyncStore) -> None:
        self._store = store

    def handle(self, event: DomainEvent) -> None:
        booking_id = uuid.UUID(event.data["booking_id"])
        org_id_raw = event.data.get("organization_id")
        org_id = uuid.UUID(org_id_raw) if org_id_raw else uuid.UUID(int=0)

        self._store.add(
            sync_id=uuid.uuid4(),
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


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------


def build_router(service: IntegrationService) -> APIRouter:
    router = APIRouter(prefix="/integrations", tags=["integrations"])

    @router.get("/calendar-events", response_model=Page[CalendarEvent])
    def list_calendar_events(
        organization_id: str | None = None,
        cursor: str | None = None,
        limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    ) -> Page[CalendarEvent]:
        return service.list_calendar_events(
            organization_id=organization_id, cursor=cursor, limit=limit
        )

    return router
