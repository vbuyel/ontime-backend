"""Calendar sync (Integrations) repository implementation."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from database.models.integration import CalendarSyncRow
from services.pagination import DEFAULT_LIMIT, clamp_limit, decode_cursor, encode_cursor

from .base import BaseSqlRepository


class SqlCalendarSyncRepository(BaseSqlRepository):
    """Append-only log of external calendar sync actions."""

    def add(
        self,
        sync_id: uuid.UUID,
        booking_id: uuid.UUID,
        organization_id: uuid.UUID,
        action: str,
        synced_at: datetime,
    ) -> dict:
        # ``sync_id`` is the outbox event id for relayed events: a redelivery hits the
        # primary key and is a no-op (idempotent handler).
        with self._transaction() as s:
            s.execute(
                pg_insert(CalendarSyncRow)
                .values(
                    id=sync_id,
                    booking_id=booking_id,
                    organization_id=organization_id,
                    action=action,
                    synced_at=synced_at,
                )
                .on_conflict_do_nothing(index_elements=["id"])
            )
        return {
            "id": sync_id,
            "booking_id": booking_id,
            "organization_id": organization_id,
            "action": action,
            "synced_at": synced_at,
        }

    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]:
        limit_val = clamp_limit(limit)
        stmt = select(CalendarSyncRow)

        if organization_id is not None:
            stmt = stmt.where(CalendarSyncRow.organization_id == organization_id)

        if cursor:
            cursor_ts, cursor_id = decode_cursor(cursor)
            stmt = stmt.where(
                or_(
                    CalendarSyncRow.synced_at > cursor_ts,
                    and_(
                        CalendarSyncRow.synced_at == cursor_ts,
                        CalendarSyncRow.id > cursor_id,
                    ),
                )
            )

        stmt = stmt.order_by(
            CalendarSyncRow.synced_at.asc(), CalendarSyncRow.id.asc()
        ).limit(limit_val + 1)

        with self._session() as s:
            rows = list(s.execute(stmt).scalars().all())

            next_cursor = None
            if len(rows) > limit_val:
                items = rows[:limit_val]
                next_cursor = encode_cursor(items[-1].synced_at, items[-1].id)
            else:
                items = rows

            return [
                {
                    "id": r.id,
                    "booking_id": r.booking_id,
                    "organization_id": r.organization_id,
                    "action": r.action,
                    "synced_at": r.synced_at,
                }
                for r in items
            ], next_cursor
