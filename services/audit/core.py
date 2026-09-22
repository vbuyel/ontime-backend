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

from fastapi import APIRouter, Query
from pydantic import BaseModel

from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page
from services.shared import DomainEvent


# ---------------------------------------------------------------------------
# Domain models
# ---------------------------------------------------------------------------


class AuditEntry(BaseModel):
    id: str
    event: str
    data: dict[str, Any]
    occurred_at: datetime
    organization_id: str | None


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

    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]: ...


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


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------


def build_router(service: AuditService) -> APIRouter:
    router = APIRouter(prefix="/audit", tags=["audit"])

    @router.get("", response_model=Page[AuditEntry])
    def list_all(
        organization_id: str | None = None,
        cursor: str | None = None,
        limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    ) -> Page[AuditEntry]:
        return service.list_all(
            organization_id=organization_id, cursor=cursor, limit=limit
        )

    return router
