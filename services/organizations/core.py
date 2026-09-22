"""
Organizations service — owns service-provider organizations.

OOP: OrganizationService encapsulates all organization state and behaviour
     behind a clean interface; internal storage is swapped via Protocol.
DIP: OrganizationService depends on OrganizationStore (an abstract Protocol),
     not on the concrete SQL repository.
"""
from __future__ import annotations

import uuid
from typing import Protocol, runtime_checkable

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page


# ---------------------------------------------------------------------------
# Domain models
# ---------------------------------------------------------------------------


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=1)
    timezone: str = "UTC"


class Organization(OrganizationCreate):
    id: str


# ---------------------------------------------------------------------------
# Storage protocol (ISP — only what OrganizationService needs)
# ---------------------------------------------------------------------------


@runtime_checkable
class OrganizationStore(Protocol):
    def add(self, organization_id: uuid.UUID, name: str, timezone_: str) -> dict: ...
    def get(self, item_id: uuid.UUID) -> dict | None: ...
    def list_all(
        self,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]: ...


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class OrganizationService:
    """
    Single-responsibility: manages the organization lifecycle.
    Receives its storage dependency via constructor (DIP).
    """

    def __init__(self, store: OrganizationStore) -> None:
        self._store = store

    def create(self, data: OrganizationCreate) -> Organization:
        raw = self._store.add(
            organization_id=uuid.uuid4(),
            name=data.name,
            timezone_=data.timezone,
        )
        return self._to_domain(raw)

    def get(self, item_id: str) -> Organization:
        try:
            pk = uuid.UUID(item_id)
        except ValueError:
            raise HTTPException(404, "Organization not found")
        raw = self._store.get(pk)
        if raw is None:
            raise HTTPException(404, "Organization not found")
        return self._to_domain(raw)

    def list_all(
        self,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> Page[Organization]:
        items, next_cursor = self._store.list_all(cursor=cursor, limit=limit)
        return Page(
            items=[self._to_domain(r) for r in items],
            next_cursor=next_cursor,
            limit=limit,
        )

    @staticmethod
    def _to_domain(raw: dict) -> Organization:
        return Organization(id=str(raw["id"]), name=raw["name"], timezone=raw["timezone"])


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------


def build_router(service: OrganizationService) -> APIRouter:
    router = APIRouter(prefix="/organizations", tags=["organizations"])

    @router.post("", response_model=Organization, status_code=201)
    def create(data: OrganizationCreate) -> Organization:
        return service.create(data)

    @router.get("", response_model=Page[Organization])
    def list_all(
        cursor: str | None = None,
        limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    ) -> Page[Organization]:
        return service.list_all(cursor=cursor, limit=limit)

    return router
