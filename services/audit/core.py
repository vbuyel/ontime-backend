"""
Audit service — consumes domain events to build an immutable audit trail.

Every booking lifecycle event (held / confirmed / rescheduled / cancelled /
completed) is persisted as an AuditEntry with the full event payload stored
as JSONB, enabling rich post-hoc querying and compliance reporting.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Protocol

from fastapi import APIRouter
from pydantic import BaseModel

from services.shared import DomainEvent


# ---------------------------------------------------------------------------
# Domain models
# ---------------------------------------------------------------------------


class AuditEntry(BaseModel):
    event: str
    data: dict[str, Any]
    occurred_at: datetime


# ---------------------------------------------------------------------------
# Storage protocol
# ---------------------------------------------------------------------------


class AuditStore(Protocol):
    def add(
        self,
        entry_id: uuid.UUID,
        event_name: str,
        data: dict,
        occurred_at: datetime,
        organization_id: uuid.UUID | None,
    ) -> dict: ...

    def list_all(self) -> list[dict]: ...


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class AuditService:
    def __init__(self, store: AuditStore) -> None:
        self._store = store

    def handle(self, event: DomainEvent) -> None:
        org_id_raw = event.data.get("organization_id")
        org_id = uuid.UUID(org_id_raw) if org_id_raw else None

        self._store.add(
            entry_id=uuid.uuid4(),
            event_name=event.name,
            data=dict(event.data),
            occurred_at=event.occurred_at,
            organization_id=org_id,
        )

    def list_all(self) -> list[AuditEntry]:
        return [
            AuditEntry(
                event=r["event"],
                data=r["data"],
                occurred_at=r["occurred_at"],
            )
            for r in self._store.list_all()
        ]


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------


def build_router(service: AuditService) -> APIRouter:
    router = APIRouter(prefix="/audit", tags=["audit"])

    @router.get("", response_model=list[AuditEntry])
    def list_all() -> list[AuditEntry]:
        return service.list_all()

    return router
