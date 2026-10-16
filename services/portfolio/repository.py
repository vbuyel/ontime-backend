"""Portfolio storage contract (abstract repository)."""
from __future__ import annotations

import uuid
from abc import abstractmethod
from typing import Any

from services.portfolio.records import PortfolioItemRecord
from services.shared.base_repository import BaseRepository


class AbstractPortfolioRepository(BaseRepository):
    """Portfolio storage.

    Implemented by ``database.repositories.portfolio.SqlPortfolioRepository``.
    """

    @abstractmethod
    def list_items(self, personnel_id: uuid.UUID) -> list[PortfolioItemRecord]:
        ...

    @abstractmethod
    def get_item(self, personnel_id: uuid.UUID, item_id: uuid.UUID) -> PortfolioItemRecord | None:
        ...

    @abstractmethod
    def add_item(
        self, personnel_id: uuid.UUID, storage_key: str, description: str
    ) -> PortfolioItemRecord | None:
        """Append; ``None`` when the master already has ``MAX_ITEMS``."""

    @abstractmethod
    def update_item(
        self, personnel_id: uuid.UUID, item_id: uuid.UUID, changes: dict[str, Any]
    ) -> PortfolioItemRecord | None:
        ...

    @abstractmethod
    def delete_item(
        self, personnel_id: uuid.UUID, item_id: uuid.UUID, organization_id: uuid.UUID
    ) -> bool:
        """Delete, close the gap and queue the S3 object removal (outbox)."""
