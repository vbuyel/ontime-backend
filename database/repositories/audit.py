"""Audit log repository implementation."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from database.models.audit import AuditLogRow
from services.pagination import DEFAULT_LIMIT, clamp_limit, decode_cursor, encode_cursor

from .base import BaseSqlRepository


class SqlAuditRepository(BaseSqlRepository):
    """Immutable audit trail for all domain events."""

    def add(
        self,
        entry_id: uuid.UUID,
        event_name: str,
        data: dict,
        occurred_at: datetime,
        organization_id: uuid.UUID | None = None,
    ) -> dict:
        # ``entry_id`` is the outbox event id for relayed events: a redelivery hits the
        # primary key and is a no-op (idempotent handler).
        with self._transaction() as s:
            s.execute(
                pg_insert(AuditLogRow)
                .values(
                    id=entry_id,
                    organization_id=organization_id,
                    event=event_name,
                    data=data,
                    occurred_at=occurred_at,
                )
                .on_conflict_do_nothing(index_elements=["id"])
            )
        return {
            "id": entry_id,
            "event": event_name,
            "data": data,
            "occurred_at": occurred_at,
            "organization_id": organization_id,
        }

    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]:
        limit_val = clamp_limit(limit)
        stmt = select(AuditLogRow)

        if organization_id is not None:
            stmt = stmt.where(AuditLogRow.organization_id == organization_id)

        if cursor:
            cursor_ts, cursor_id = decode_cursor(cursor)
            stmt = stmt.where(
                or_(
                    AuditLogRow.occurred_at > cursor_ts,
                    and_(
                        AuditLogRow.occurred_at == cursor_ts,
                        AuditLogRow.id > cursor_id,
                    ),
                )
            )

        stmt = stmt.order_by(
            AuditLogRow.occurred_at.asc(), AuditLogRow.id.asc()
        ).limit(limit_val + 1)

        with self._session() as s:
            rows = list(s.execute(stmt).scalars().all())

            next_cursor = None
            if len(rows) > limit_val:
                items = rows[:limit_val]
                next_cursor = encode_cursor(items[-1].occurred_at, items[-1].id)
            else:
                items = rows

            return [
                {
                    "id": r.id,
                    "event": r.event,
                    "data": r.data,
                    "occurred_at": r.occurred_at,
                    "organization_id": r.organization_id,
                }
                for r in items
            ], next_cursor
