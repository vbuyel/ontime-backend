"""
Notifications service — reacts to booking events and persists notification records.

The organization_id is expected in every booking event's data payload
(BookingService publishes it). Falls back gracefully if absent.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Protocol

from fastapi import APIRouter
from pydantic import BaseModel

from services.shared import DomainEvent


# ---------------------------------------------------------------------------
# Domain models
# ---------------------------------------------------------------------------


class Notification(BaseModel):
    booking_id: str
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

    def list_all(self) -> list[dict]: ...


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

    def list_all(self) -> list[Notification]:
        return [
            Notification(
                booking_id=str(r["booking_id"]),
                kind=r["kind"],
                created_at=r["created_at"],
            )
            for r in self._store.list_all()
        ]


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------


def build_router(service: NotificationService) -> APIRouter:
    router = APIRouter(prefix="/notifications", tags=["notifications"])

    @router.get("", response_model=list[Notification])
    def list_all() -> list[Notification]:
        return service.list_all()

    return router
