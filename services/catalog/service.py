"""Catalog domain service."""
from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from services.exceptions import NotFoundError
from services.organizations.service import OrganizationService
from services.pagination import DEFAULT_LIMIT, Page

from .models import OfferedService, ServiceCreate
from .protocols import ServiceStore


def _clean(q: str | None) -> str | None:
    q = (q or "").strip()
    return q or None


class CatalogService:
    def __init__(self, organizations: OrganizationService, store: ServiceStore) -> None:
        self._orgs = organizations
        self._store = store
        self._usage_sync: Callable[[str], None] | None = None

    def set_usage_sync(self, sync: Callable[[str], None]) -> None:
        """Called after a service is added or retired so the monthly bill can follow."""
        self._usage_sync = sync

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
        self._notify(data.organization_id)
        return self._to_domain(raw)

    def get(self, item_id: str, *, include_deleted: bool = False) -> OfferedService:
        """A live service. Retired ones are 404 unless ``include_deleted`` (e-mail context)."""
        try:
            pk = uuid.UUID(item_id)
        except ValueError:
            raise NotFoundError("Service not found") from None
        raw = self._store.get(pk, include_deleted=include_deleted)
        if raw is None:
            raise NotFoundError("Service not found") from None
        return self._to_domain(raw)

    def update(self, item_id: str, changes: dict[str, Any]) -> OfferedService:
        try:
            pk = uuid.UUID(item_id)
        except ValueError:
            raise NotFoundError("Service not found") from None
        raw = self._store.update(pk, changes)
        if raw is None:
            raise NotFoundError("Service not found")
        return self._to_domain(raw)

    def delete(self, item_id: str) -> None:
        """Retire a service: no new bookings, existing ones (and their history) stay."""
        existing = self.get(item_id)
        try:
            pk = uuid.UUID(item_id)
        except ValueError:
            raise NotFoundError("Service not found") from None
        if self._store.soft_delete(pk) is None:
            raise NotFoundError("Service not found")
        self._notify(existing.organization_id)

    def _notify(self, organization_id: str) -> None:
        if self._usage_sync is not None:
            self._usage_sync(organization_id)

    def list_all(
        self,
        organization_id: str | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
        active: bool | None = None,
        q: str | None = None,
    ) -> Page[OfferedService]:
        org_uuid = uuid.UUID(organization_id) if organization_id else None
        items, next_cursor = self._store.list_all(
            organization_id=org_uuid, cursor=cursor, limit=limit, active=active, q=_clean(q)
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
