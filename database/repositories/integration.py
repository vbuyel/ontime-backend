"""Calendar sync (Integrations) repository implementation."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select

from database.models.integration import CalendarSyncRow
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
        row = CalendarSyncRow(
            id=sync_id,
            booking_id=booking_id,
            organization_id=organization_id,
            action=action,
            synced_at=synced_at,
        )
        with self._transaction() as s:
            s.add(row)
            s.flush()
            return {
                "id": row.id,
                "booking_id": row.booking_id,
                "action": row.action,
                "synced_at": row.synced_at,
            }

    def list_all(self) -> list[dict]:
        with self._session() as s:
            rows = s.execute(select(CalendarSyncRow)).scalars().all()
            return [
                {
                    "id": r.id,
                    "booking_id": r.booking_id,
                    "action": r.action,
                    "synced_at": r.synced_at,
                }
                for r in rows
            ]
