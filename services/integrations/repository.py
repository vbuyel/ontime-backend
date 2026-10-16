"""Calendar-sync log storage contract (abstract repository)."""
from __future__ import annotations

import uuid
from abc import abstractmethod

from services.integrations.records import CalendarSyncRecord
from services.pagination import DEFAULT_LIMIT
from services.shared.base_repository import BaseRepository


class AbstractCalendarSyncRepository(BaseRepository):
    """Calendar-sync log storage.

    Implemented by ``database.repositories.integration.SqlCalendarSyncRepository``.
    """

    @abstractmethod
    def add(self, entry: CalendarSyncRecord) -> CalendarSyncRecord:
        """``entry.id`` is the outbox event id for relayed events: a redelivery hits the
        primary key and is a no-op (idempotent handler)."""

    @abstractmethod
    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[CalendarSyncRecord], str | None]:
        ...
