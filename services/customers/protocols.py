"""Customer storage protocol (ISP / DIP)."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Protocol

from services.pagination import DEFAULT_LIMIT


class CustomerStore(Protocol):
    def add(
        self,
        customer_id: uuid.UUID,
        first_name: str,
        last_name: str,
        phone: str,
        email: str | None,
    ) -> dict: ...
    def get(self, item_id: uuid.UUID) -> dict | None: ...
    def get_by_phone(self, phone: str) -> dict | None: ...
    def link_to_organization(
        self,
        organization_id: uuid.UUID,
        customer_id: uuid.UUID,
        contact_visible: bool = True,
    ) -> bool:
        """Add to the organization's client base. Returns False if already linked."""
        ...
    def get_for_organization(
        self, organization_id: uuid.UUID, customer_id: uuid.UUID
    ) -> dict | None:
        """A client of the base with the e-mail hidden unless ``contact_visible``."""
        ...
    def is_linked(self, organization_id: uuid.UUID, customer_id: uuid.UUID) -> bool: ...
    def update(
        self, organization_id: uuid.UUID, customer_id: uuid.UUID, changes: dict[str, Any]
    ) -> dict | None: ...
    def update_own_profile(
        self, customer_id: uuid.UUID, changes: dict[str, Any]
    ) -> dict | None: ...
    def remove_from_organization(
        self, organization_id: uuid.UUID, customer_id: uuid.UUID, now: datetime
    ) -> bool: ...
    def list_for_organization(
        self,
        organization_id: uuid.UUID,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
        phone: str | None = None,
        q: str | None = None,
    ) -> tuple[list[dict], str | None]: ...
