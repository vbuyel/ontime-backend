"""
Personnel service — owns staff, rooms, equipment, skills, and work schedules.

Working hours are stored per-weekday in the DB; the domain model exposes
a single work_start / work_end pair that represents the hours for the
queried day (or the earliest weekday on record when no day context exists).
"""
from __future__ import annotations

import uuid
from datetime import date, time
from typing import Protocol

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from services.organizations import OrganizationService
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page


# ---------------------------------------------------------------------------
# Domain models
# ---------------------------------------------------------------------------


class PersonnelCreate(BaseModel):
    organization_id: str
    name: str = Field(min_length=1)
    service_ids: set[str]
    work_start: time = time(9, 0)
    work_end: time = time(17, 0)


class Personnel(PersonnelCreate):
    id: str


# ---------------------------------------------------------------------------
# Storage protocol
# ---------------------------------------------------------------------------


class PersonnelStore(Protocol):
    def add(
        self,
        personnel_id: uuid.UUID,
        organization_id: uuid.UUID,
        name: str,
        service_ids: set[uuid.UUID],
        work_start: time,
        work_end: time,
    ) -> dict: ...
    def get(self, item_id: uuid.UUID) -> dict | None: ...
    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]: ...
    def eligible(
        self, service_id: uuid.UUID, day: date | None = None
    ) -> list[dict]: ...


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class PersonnelService:
    def __init__(
        self, organizations: OrganizationService, store: PersonnelStore
    ) -> None:
        self._orgs = organizations
        self._store = store

    def create(self, data: PersonnelCreate) -> Personnel:
        self._orgs.get(data.organization_id)
        raw = self._store.add(
            personnel_id=uuid.uuid4(),
            organization_id=uuid.UUID(data.organization_id),
            name=data.name,
            service_ids={uuid.UUID(sid) for sid in data.service_ids},
            work_start=data.work_start,
            work_end=data.work_end,
        )
        return self._to_domain(raw)

    def get(self, item_id: str) -> Personnel:
        try:
            pk = uuid.UUID(item_id)
        except ValueError:
            raise HTTPException(404, "Personnel not found")
        raw = self._store.get(pk)
        if raw is None:
            raise HTTPException(404, "Personnel not found")
        return self._to_domain(raw)

    def list_all(
        self,
        organization_id: str | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> Page[Personnel]:
        org_uuid = uuid.UUID(organization_id) if organization_id else None
        items, next_cursor = self._store.list_all(
            organization_id=org_uuid, cursor=cursor, limit=limit
        )
        return Page(
            items=[self._to_domain(r) for r in items],
            next_cursor=next_cursor,
            limit=limit,
        )

    def eligible(self, service_id: str, day: date | None = None) -> list[Personnel]:
        """Return personnel eligible for *service_id*, optionally filtered by *day*."""
        try:
            sid = uuid.UUID(service_id)
        except ValueError:
            return []
        return [self._to_domain(r) for r in self._store.eligible(sid, day)]

    @staticmethod
    def _to_domain(raw: dict) -> Personnel:
        return Personnel(
            id=str(raw["id"]),
            organization_id=str(raw["organization_id"]),
            name=raw["name"],
            service_ids={str(sid) for sid in raw["service_ids"]},
            work_start=raw["work_start"],
            work_end=raw["work_end"],
        )


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------


def build_router(service: PersonnelService) -> APIRouter:
    router = APIRouter(prefix="/personnel", tags=["personnel"])

    @router.post("", response_model=Personnel, status_code=201)
    def create(data: PersonnelCreate) -> Personnel:
        return service.create(data)

    @router.get("", response_model=Page[Personnel])
    def list_all(
        organization_id: str | None = None,
        cursor: str | None = None,
        limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    ) -> Page[Personnel]:
        return service.list_all(
            organization_id=organization_id, cursor=cursor, limit=limit
        )

    return router
