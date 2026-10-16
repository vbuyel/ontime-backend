"""Catalog (offered services) storage contract (abstract repository)."""
from __future__ import annotations

import uuid
from abc import abstractmethod
from typing import Any

from services.catalog.records import NewService, ServiceRecord
from services.pagination import DEFAULT_LIMIT
from services.shared.base_repository import BaseRepository


class AbstractServiceRepository(BaseRepository):
    """Catalog (offered services) storage.

    Implemented by ``database.repositories.catalog.SqlServiceRepository``.
    """

    @abstractmethod
    def add(self, new: NewService) -> ServiceRecord:
        ...

    @abstractmethod
    def get(self, item_id: uuid.UUID, include_deleted: bool = False) -> ServiceRecord | None:
        ...

    @abstractmethod
    def update(self, item_id: uuid.UUID, changes: dict[str, Any]) -> ServiceRecord | None:
        """Apply a partial update; ``None`` when the service does not exist (or is deleted)."""

    @abstractmethod
    def soft_delete(self, item_id: uuid.UUID) -> ServiceRecord | None:
        """Retire a service: hidden from lists, no new bookings; existing ones are kept."""

    @abstractmethod
    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
        active: bool | None = None,
        q: str | None = None,
    ) -> tuple[list[ServiceRecord], str | None]:
        ...
