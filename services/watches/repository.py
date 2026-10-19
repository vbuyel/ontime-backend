"""Slot-watch storage contract (abstract repository)."""
from __future__ import annotations

import uuid
from abc import abstractmethod
from datetime import datetime

from services.shared.base_repository import BaseRepository

from .records import NewSlotWatch, SlotWatchRecord


class AbstractWatchRepository(BaseRepository):
    """Implemented by ``database.repositories.watch.SqlWatchRepository``."""

    @abstractmethod
    def add(self, new: NewSlotWatch) -> SlotWatchRecord: ...

    @abstractmethod
    def list_for_customer(self, customer_id: uuid.UUID, limit: int) -> list[SlotWatchRecord]:
        """Newest first."""

    @abstractmethod
    def count_active(self, customer_id: uuid.UUID) -> int: ...

    @abstractmethod
    def cancel(self, watch_id: uuid.UUID, customer_id: uuid.UUID) -> bool:
        """Withdraw an active watch of this client; ``False`` when there is none."""

    @abstractmethod
    def active(self, organization_id: uuid.UUID | None, limit: int) -> list[SlotWatchRecord]:
        """Active watches (of one organization, or all), oldest first."""

    @abstractmethod
    def finish(self, watch_id: uuid.UUID, status: str) -> bool:
        """``active`` -> *status*; ``False`` when it was no longer active (idempotent)."""

    @abstractmethod
    def expire_past(self, now: datetime) -> int:
        """Active watches whose window has ended become ``expired``."""
