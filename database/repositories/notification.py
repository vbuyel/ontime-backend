"""Notification repository implementation."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select

from database.models.notification import NotificationRow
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
                "kind": row.kind,
                "created_at": row.created_at,
            }

    def list_all(self) -> list[dict]:
        with self._session() as s:
            rows = s.execute(select(NotificationRow)).scalars().all()
            return [
                {
                    "id": r.id,
                    "booking_id": r.booking_id,
                    "kind": r.kind,
                    "created_at": r.created_at,
                }
                for r in rows
            ]
