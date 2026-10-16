"""Organization storage contract (abstract repository)."""
from __future__ import annotations

import uuid
from abc import abstractmethod
from datetime import datetime
from typing import Any

from services.organizations.records import OrganizationRecord
from services.pagination import DEFAULT_LIMIT
from services.shared.base_repository import BaseRepository


class AbstractOrganizationRepository(BaseRepository):
    """Organization storage.

    Implemented by ``database.repositories.organization.SqlOrganizationRepository``.
    """

    @abstractmethod
    def add(self, organization_id: uuid.UUID, name: str, timezone_: str) -> OrganizationRecord:
        ...

    @abstractmethod
    def update(self, item_id: uuid.UUID, changes: dict[str, Any]) -> OrganizationRecord | None:
        """Partial update of name / timezone / booking settings; ``None`` if missing."""

    @abstractmethod
    def soft_delete(self, item_id: uuid.UUID, now: datetime) -> bool:
        """Archive an organization (open question A.7): no physical DELETE, ever."""

    @abstractmethod
    def get(self, item_id: uuid.UUID, include_deleted: bool = False) -> OrganizationRecord | None:
        ...

    @abstractmethod
    def list_all(
        self, cursor: str | None = None, limit: int = DEFAULT_LIMIT
    ) -> tuple[list[OrganizationRecord], str | None]:
        ...
