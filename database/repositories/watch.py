"""Slot watches storage."""
from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select, update

from database.models.watch import SlotWatchRow
from services.watches.records import NewSlotWatch, SlotWatchRecord
from services.watches.repository import AbstractWatchRepository

from .base import BaseSqlRepository, to_record

ACTIVE = "active"


def _record(row: SlotWatchRow) -> SlotWatchRecord:
    return to_record(SlotWatchRecord, row)


class SqlWatchRepository(BaseSqlRepository, AbstractWatchRepository):
    def add(self, new: NewSlotWatch) -> SlotWatchRecord:
        row = SlotWatchRow(**dataclasses.asdict(new), status=ACTIVE)
        with self._transaction() as s:
            s.add(row)
            s.flush()
            s.refresh(row)
            return _record(row)

    def list_for_customer(self, customer_id: uuid.UUID, limit: int) -> list[SlotWatchRecord]:
        stmt = (
            select(SlotWatchRow)
            .where(SlotWatchRow.customer_id == customer_id)
            .order_by(SlotWatchRow.created_at.desc(), SlotWatchRow.id)
            .limit(limit)
        )
        with self._session() as s:
            return [_record(row) for row in s.scalars(stmt)]

    def count_active(self, customer_id: uuid.UUID) -> int:
        stmt = select(func.count()).where(
            SlotWatchRow.customer_id == customer_id, SlotWatchRow.status == ACTIVE
        )
        with self._session() as s:
            return int(s.execute(stmt).scalar_one())

    def cancel(self, watch_id: uuid.UUID, customer_id: uuid.UUID) -> bool:
        stmt = (
            update(SlotWatchRow)
            .where(
                SlotWatchRow.id == watch_id,
                SlotWatchRow.customer_id == customer_id,
                SlotWatchRow.status == ACTIVE,
            )
            .values(status="cancelled")
        )
        with self._transaction() as s:
            return bool(s.execute(stmt).rowcount)  # type: ignore[attr-defined]

    def active(self, organization_id: uuid.UUID | None, limit: int) -> list[SlotWatchRecord]:
        stmt = select(SlotWatchRow).where(SlotWatchRow.status == ACTIVE)
        if organization_id is not None:
            stmt = stmt.where(SlotWatchRow.organization_id == organization_id)
        stmt = stmt.order_by(SlotWatchRow.created_at, SlotWatchRow.id).limit(limit)
        with self._session() as s:
            return [_record(row) for row in s.scalars(stmt)]

    def finish(self, watch_id: uuid.UUID, status: str) -> bool:
        values: dict[str, object] = {"status": status}
        if status == "notified":
            values["notified_at"] = datetime.now(UTC)
        stmt = (
            update(SlotWatchRow)
            .where(SlotWatchRow.id == watch_id, SlotWatchRow.status == ACTIVE)
            .values(**values)
        )
        with self._transaction() as s:
            return bool(s.execute(stmt).rowcount)  # type: ignore[attr-defined]

    def expire_past(self, now: datetime) -> int:
        stmt = (
            update(SlotWatchRow)
            .where(SlotWatchRow.status == ACTIVE, SlotWatchRow.window_end < now)
            .values(status="expired")
        )
        with self._transaction() as s:
            return int(s.execute(stmt).rowcount or 0)  # type: ignore[attr-defined]
