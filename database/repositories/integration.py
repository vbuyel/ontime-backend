"""Calendar-sync repository: an append-only log of external calendar sync actions."""
from __future__ import annotations

import dataclasses
import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from database.models.integration import CalendarSyncRow
from services.integrations.records import CalendarSyncRecord
from services.integrations.repository import AbstractCalendarSyncRepository
from services.pagination import DEFAULT_LIMIT

from .base import BaseSqlRepository, to_record
from .paging import Keyset

_KEYSET = Keyset(CalendarSyncRow.synced_at, CalendarSyncRow.id)


class SqlCalendarSyncRepository(BaseSqlRepository, AbstractCalendarSyncRepository):
    def add(self, entry: CalendarSyncRecord) -> CalendarSyncRecord:
        """``entry.id`` is the outbox event id for relayed events: a redelivery hits the
        primary key and is a no-op (idempotent handler)."""
        insert = pg_insert(CalendarSyncRow).values(**dataclasses.asdict(entry))
        with self._transaction() as s:
            s.execute(insert.on_conflict_do_nothing(index_elements=["id"]))
        return entry

    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[CalendarSyncRecord], str | None]:
        stmt = select(CalendarSyncRow)
        if organization_id is not None:
            stmt = stmt.where(CalendarSyncRow.organization_id == organization_id)
        with self._session() as s:
            rows, next_cursor = _KEYSET.page(s, stmt, cursor, limit)
            return [to_record(CalendarSyncRecord, r) for r in rows], next_cursor
