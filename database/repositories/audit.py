"""Audit log repository implementation."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select

from database.models.audit import AuditLogRow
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
        row = AuditLogRow(
            id=entry_id,
            organization_id=organization_id,
            event=event_name,
            data=data,
            occurred_at=occurred_at,
        )
        with self._transaction() as s:
            s.add(row)
            s.flush()
            return {
                "id": row.id,
                "event": row.event,
                "data": row.data,
                "occurred_at": row.occurred_at,
            }

    def list_all(self) -> list[dict]:
        with self._session() as s:
            rows = s.execute(
                select(AuditLogRow).order_by(AuditLogRow.occurred_at)
            ).scalars().all()
            return [
                {
                    "id": r.id,
                    "event": r.event,
                    "data": r.data,
                    "occurred_at": r.occurred_at,
                }
                for r in rows
            ]
