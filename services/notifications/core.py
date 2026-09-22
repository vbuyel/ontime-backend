"""
Notifications service — reacts to booking events and persists notification records.

The organization_id is expected in every booking event's data payload
(BookingService publishes it). Falls back gracefully if absent.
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


class Notification(BaseModel):
    id: str
    booking_id: str
    organization_id: str | None
    kind: str
    created_at: datetime


# ---------------------------------------------------------------------------
# Storage protocol
# ---------------------------------------------------------------------------


class NotificationStore(Protocol):
    def add(
        self,
        notification_id: uuid.UUID,
        organization_id: uuid.UUID,
        booking_id: uuid.UUID,
        kind: str,
        occurred_at: datetime,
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


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------


def build_router(service: NotificationService) -> APIRouter:
    router = APIRouter(prefix="/notifications", tags=["notifications"])

    @router.get("", response_model=Page[Notification])
    def list_all(
        organization_id: str | None = None,
        cursor: str | None = None,
        limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    ) -> Page[Notification]:
        return service.list_all(
            organization_id=organization_id, cursor=cursor, limit=limit
        )

    return router
