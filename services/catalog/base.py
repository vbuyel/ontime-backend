"""Catalog service contract (abstract base class)."""
from __future__ import annotations

from abc import abstractmethod
from typing import Any

from services.catalog.models import OfferedService, ServiceCreate
from services.pagination import DEFAULT_LIMIT, Page
from services.shared.base_service import BaseService


class AbstractCatalogService(BaseService):
    """Catalog use cases. Implemented by ``services.catalog.service.CatalogService``."""

    @abstractmethod
    def create(self, data: ServiceCreate) -> OfferedService:
        ...

    @abstractmethod
    def get(self, item_id: str, *, include_deleted: bool = False) -> OfferedService:
        """A live service. Retired ones are 404 unless ``include_deleted`` (e-mail context)."""

    @abstractmethod
    def update(self, item_id: str, changes: dict[str, Any]) -> OfferedService:
        ...

    @abstractmethod
    def delete(self, item_id: str) -> None:
        """Retire a service: no new bookings, existing ones (and their history) stay."""

    @abstractmethod
    def list_all(
        self,
        organization_id: str | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
        active: bool | None = None,
        q: str | None = None,
    ) -> Page[OfferedService]:
        ...
