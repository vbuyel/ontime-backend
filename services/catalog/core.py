"""
Catalog service — owns offered services, durations, pricing, and constraints.
"""
from __future__ import annotations

import uuid
from typing import Protocol

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from services.organizations import OrganizationService
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page


# ---------------------------------------------------------------------------
# Domain models
# ---------------------------------------------------------------------------


class ServiceCreate(BaseModel):
    organization_id: str
    name: str = Field(min_length=1)
    duration_minutes: int = Field(default=60, gt=0)
    cost: float = Field(default=0.0, ge=0)
    currency: str = Field(default="USD", min_length=3, max_length=3)


class OfferedService(ServiceCreate):
    id: str
    version: int = 1
    active: bool = True


# ---------------------------------------------------------------------------
# Storage protocol
# ---------------------------------------------------------------------------


class ServiceStore(Protocol):
    def add(
        self,
        service_id: uuid.UUID,
        organization_id: uuid.UUID,
        name: str,
        duration_minutes: int,
        cost: float,
        currency: str,
    ) -> dict: ...
    def get(self, item_id: uuid.UUID) -> dict | None: ...
    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]: ...


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class CatalogService:
    def __init__(self, organizations: OrganizationService, store: ServiceStore) -> None:
        self._orgs = organizations
        self._store = store

    def create(self, data: ServiceCreate) -> OfferedService:
        # Validate that the organization exists.
        self._orgs.get(data.organization_id)
        raw = self._store.add(
            service_id=uuid.uuid4(),
            organization_id=uuid.UUID(data.organization_id),
            name=data.name,
            duration_minutes=data.duration_minutes,
            cost=data.cost,
            currency=data.currency,
        )
        return self._to_domain(raw)

    def get(self, item_id: str) -> OfferedService:
        try:
            pk = uuid.UUID(item_id)
        except ValueError:
            raise HTTPException(404, "Service not found")
        raw = self._store.get(pk)
        if raw is None:
            raise HTTPException(404, "Service not found")
        return self._to_domain(raw)

    def list_all(
        self,
        organization_id: str | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> Page[OfferedService]:
        org_uuid = uuid.UUID(organization_id) if organization_id else None
        items, next_cursor = self._store.list_all(
            organization_id=org_uuid, cursor=cursor, limit=limit
        )
        return Page(
            items=[self._to_domain(r) for r in items],
            next_cursor=next_cursor,
            limit=limit,
        )

    @staticmethod
    def _to_domain(raw: dict) -> OfferedService:
        return OfferedService(
            id=str(raw["id"]),
            organization_id=str(raw["organization_id"]),
            name=raw["name"],
            duration_minutes=raw["duration_minutes"],
            cost=raw["cost"],
            currency=raw.get("currency", "USD"),
            version=raw.get("version", 1),
            active=raw.get("active", True),
        )


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------


def build_router(service: CatalogService) -> APIRouter:
    router = APIRouter(prefix="/services", tags=["services"])

    @router.post("", response_model=OfferedService, status_code=201)
    def create(data: ServiceCreate) -> OfferedService:
        return service.create(data)

    @router.get("", response_model=Page[OfferedService])
    def list_all(
        organization_id: str | None = None,
        cursor: str | None = None,
        limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    ) -> Page[OfferedService]:
        return service.list_all(
            organization_id=organization_id, cursor=cursor, limit=limit
        )

    return router
