"""Notification repository implementation."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import and_, or_, select

from database.models.notification import NotificationRow
from services.pagination import DEFAULT_LIMIT, clamp_limit, decode_cursor, encode_cursor

from .base import BaseSqlRepository


class SqlNotificationRepository(BaseSqlRepository):
    """Append-only log of booking lifecycle notifications."""

    def add(
        self,
        notification_id: uuid.UUID,
        organization_id: uuid.UUID,
        booking_id: uuid.UUID,
        kind: str,
        occurred_at: datetime,
    ) -> dict:
        row = NotificationRow(
            id=notification_id,
            organization_id=organization_id,
            booking_id=booking_id,
            kind=kind,
            channel="internal",
            status="queued",
        )
        with self._transaction() as s:
            s.add(row)
            s.flush()
            return {
                "id": row.id,
                "booking_id": row.booking_id,
                "organization_id": row.organization_id,
                "kind": row.kind,
                "created_at": row.created_at,
            }

    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]:
        limit_val = clamp_limit(limit)
        stmt = select(NotificationRow)

        if organization_id is not None:
            stmt = stmt.where(NotificationRow.organization_id == organization_id)

        if cursor:
            cursor_ts, cursor_id = decode_cursor(cursor)
            stmt = stmt.where(
                or_(
                    NotificationRow.created_at > cursor_ts,
                    and_(
                        NotificationRow.created_at == cursor_ts,
                        NotificationRow.id > cursor_id,
                    ),
                )
            )

        stmt = stmt.order_by(
            NotificationRow.created_at.asc(), NotificationRow.id.asc()
        ).limit(limit_val + 1)

        with self._session() as s:
            rows = list(s.execute(stmt).scalars().all())

            next_cursor = None
            if len(rows) > limit_val:
                items = rows[:limit_val]
                next_cursor = encode_cursor(items[-1].created_at, items[-1].id)
            else:
                items = rows

            return [
                {
                    "id": r.id,
                    "booking_id": r.booking_id,
                    "organization_id": r.organization_id,
                    "kind": r.kind,
                    "created_at": r.created_at,
                }
                for r in items
            ], next_cursor
