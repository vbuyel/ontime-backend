"""Organization domain service."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from services.exceptions import NotFoundError
from services.organizations.base import AbstractOrganizationService
from services.pagination import DEFAULT_LIMIT, Page

from .models import Address, Organization, OrganizationCreate, OrganizationSettingsUpdate
from .records import OrganizationRecord
from .repository import AbstractOrganizationRepository


class OrganizationService(AbstractOrganizationService):
    """
    Single-responsibility: manages the organization lifecycle.
    Receives its storage dependency via constructor (DIP).
    """

    def __init__(self, store: AbstractOrganizationRepository) -> None:
        self._store = store

    def create(self, data: OrganizationCreate) -> Organization:
        raw = self._store.add(
            organization_id=uuid.uuid4(),
            name=data.name,
            timezone_=data.timezone,
        )
        return self._to_domain(raw)

    def get(self, item_id: str, *, include_deleted: bool = False) -> Organization:
        """A live organization; ``include_deleted`` is for internal lookups (e-mail context)."""
        try:
            pk = uuid.UUID(item_id)
        except ValueError:
            raise NotFoundError("Organization not found") from None
        raw = self._store.get(pk, include_deleted=include_deleted)
        if raw is None:
            raise NotFoundError("Organization not found") from None
        return self._to_domain(raw)

    def update_settings(self, item_id: str, data: OrganizationSettingsUpdate) -> Organization:
        return self.update(item_id, data.model_dump(exclude_none=True))

    def update(self, item_id: str, changes: dict[str, Any]) -> Organization:
        """Apply the fields the client sent (see ``OrganizationUpdate.changes()``)."""
        try:
            pk = uuid.UUID(item_id)
        except ValueError:
            raise NotFoundError("Organization not found") from None
        raw = self._store.update(pk, changes)
        if raw is None:
            raise NotFoundError("Organization not found")
        return self._to_domain(raw)

    def delete(self, item_id: str) -> None:
        """Archive the organization (soft delete + anonymisation, see the repository)."""
        try:
            pk = uuid.UUID(item_id)
        except ValueError:
            raise NotFoundError("Organization not found") from None
        if not self._store.soft_delete(pk, datetime.now(UTC)):
            raise NotFoundError("Organization not found")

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
    def _to_domain(raw: OrganizationRecord) -> Organization:
        return Organization(
            id=str(raw.id),
            name=raw.name,
            timezone=raw.timezone,
            slot_step_minutes=raw.slot_step_minutes,
            min_lead_minutes=raw.min_lead_minutes,
            address=Address.model_validate(raw.address) if raw.address else None,
            legal_form=raw.legal_form,
            unp=raw.unp,
            legal_address=(
                Address.model_validate(raw.legal_address) if raw.legal_address else None
            ),
            registration_date=raw.registration_date,
        )
