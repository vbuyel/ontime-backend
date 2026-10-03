"""Customer storage protocol (ISP / DIP)."""
from __future__ import annotations

import uuid
from typing import Protocol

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
    def link_to_organization(self, organization_id: uuid.UUID, customer_id: uuid.UUID) -> bool:
        """Add to the organization's client base. Returns False if already linked."""
        ...
    def is_linked(self, organization_id: uuid.UUID, customer_id: uuid.UUID) -> bool: ...
    def list_for_organization(
        self,
        organization_id: uuid.UUID,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]: ...
