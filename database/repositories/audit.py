"""Audit repository: an immutable trail of domain events."""
from __future__ import annotations

import dataclasses
import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from database.models.audit import AuditLogRow
from services.audit.records import AuditRecord
from services.audit.repository import AbstractAuditRepository
from services.pagination import DEFAULT_LIMIT

from .base import BaseSqlRepository, to_record
from .paging import Keyset

_KEYSET = Keyset(AuditLogRow.occurred_at, AuditLogRow.id)


class SqlAuditRepository(BaseSqlRepository, AbstractAuditRepository):
    def add(self, entry: AuditRecord) -> AuditRecord:
        """``entry.id`` is the outbox event id for relayed events: a redelivery hits the
        primary key and is a no-op (idempotent handler)."""
        insert = pg_insert(AuditLogRow).values(**dataclasses.asdict(entry))
        with self._transaction() as s:
            s.execute(insert.on_conflict_do_nothing(index_elements=["id"]))
        return entry

    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[AuditRecord], str | None]:
        stmt = select(AuditLogRow)
        if organization_id is not None:
            stmt = stmt.where(AuditLogRow.organization_id == organization_id)
        with self._session() as s:
            rows, next_cursor = _KEYSET.page(s, stmt, cursor, limit)
            return [to_record(AuditRecord, r) for r in rows], next_cursor
