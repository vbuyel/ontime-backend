"""Personnel domain service."""
from __future__ import annotations

import uuid
from datetime import date

from services.exceptions import NotFoundError
from services.organizations.service import OrganizationService
from services.pagination import DEFAULT_LIMIT, Page

from .models import Personnel, PersonnelCreate
from .protocols import PersonnelStore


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
            raise NotFoundError("Personnel not found") from None
        raw = self._store.get(pk)
        if raw is None:
            raise NotFoundError("Personnel not found") from None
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
