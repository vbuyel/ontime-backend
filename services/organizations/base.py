"""Organization service contract (abstract base class)."""
from __future__ import annotations

from abc import abstractmethod
from typing import Any

from services.organizations.models import (
    Organization,
    OrganizationCreate,
    OrganizationSettingsUpdate,
)
from services.pagination import DEFAULT_LIMIT, Page
from services.shared.base_service import BaseService


class AbstractOrganizationService(BaseService):
    """Organization use cases.

    Implemented by ``services.organizations.service.OrganizationService``.
    """

    @abstractmethod
    def create(self, data: OrganizationCreate) -> Organization: ...

    @abstractmethod
    def get(self, item_id: str, *, include_deleted: bool = False) -> Organization:
        """A live organization; ``include_deleted`` is for internal lookups (e-mail context)."""

    @abstractmethod
    def update_settings(self, item_id: str, data: OrganizationSettingsUpdate) -> Organization: ...

    @abstractmethod
    def update(self, item_id: str, changes: dict[str, Any]) -> Organization:
        """Apply the fields the client sent (see ``OrganizationUpdate.changes()``)."""

    @abstractmethod
    def delete(self, item_id: str) -> None:
        """Archive the organization (soft delete + anonymisation, see the repository)."""

    @abstractmethod
    def list_all(
        self,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> Page[Organization]: ...
