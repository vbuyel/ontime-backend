"""Catalog (offered services) repository implementation."""
from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from psycopg.errors import ExclusionViolation
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from database.models.booking import BookingRow
from database.models.catalog import ServiceRow
from database.models.personnel import PersonnelServiceRow
from services.catalog.records import NewService, ServiceRecord
from services.catalog.repository import AbstractServiceRepository
from services.exceptions import ConflictError
from services.pagination import DEFAULT_LIMIT

from .base import BaseSqlRepository, conflicts_on, like_pattern, to_record
from .booking import _is_live, _outbox
from .paging import Keyset

_KEYSET = Keyset(ServiceRow.created_at, ServiceRow.id)


def _record(row: ServiceRow) -> ServiceRecord:
    return to_record(ServiceRecord, row, cost=float(row.cost))


def _overlapping_duration() -> Any:
    return conflicts_on(
        ExclusionViolation,
        lambda: ConflictError("The new duration overlaps other bookings of the same master"),
    )


class SqlServiceRepository(BaseSqlRepository, AbstractServiceRepository):
    def add(self, new: NewService) -> ServiceRecord:
        row = ServiceRow(**dataclasses.asdict(new), version=1, active=True)
        with self._transaction() as s:
            s.add(row)
            s.flush()
            return _record(row)

    def get(self, item_id: uuid.UUID, include_deleted: bool = False) -> ServiceRecord | None:
        with self._session() as s:
            row = s.get(ServiceRow, item_id)
            if row is None or (row.deleted_at is not None and not include_deleted):
                return None
            return _record(row)

    def update(self, item_id: uuid.UUID, changes: dict[str, Any]) -> ServiceRecord | None:
        """Apply a partial update; ``None`` when the service does not exist (or is deleted).

        A price or duration change bumps ``version``. A new duration also reaches the
        client's *future* bookings of this service (open question A.8 -> yes): their
        ``ends_at`` is recomputed, the price snapshot stays. If a longer duration would
        collide with the next booking of the same master the whole change is refused.
        """
        with _overlapping_duration(), self._transaction() as s:
            row = s.get(ServiceRow, item_id, with_for_update=True)
            if row is None or row.deleted_at is not None:
                return None
            old_duration = row.duration_minutes
            _apply(row, changes)
            s.flush()
            if row.duration_minutes != old_duration:
                _stretch_future_bookings(s, row)
            s.refresh(row)
            return _record(row)

    def soft_delete(self, item_id: uuid.UUID) -> ServiceRecord | None:
        """Retire a service: hidden from lists, no new bookings; existing ones are kept."""
        with self._transaction() as s:
            row = s.get(ServiceRow, item_id, with_for_update=True)
            if row is None or row.deleted_at is not None:
                return None
            row.deleted_at = datetime.now(UTC)
            row.active = False
            s.execute(delete(PersonnelServiceRow).where(PersonnelServiceRow.service_id == item_id))
            s.flush()
            return _record(row)

    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
        active: bool | None = None,
        q: str | None = None,
    ) -> tuple[list[ServiceRecord], str | None]:
        stmt = select(ServiceRow).where(ServiceRow.deleted_at.is_(None))
        if organization_id is not None:
            stmt = stmt.where(ServiceRow.organization_id == organization_id)
        if active is not None:
            stmt = stmt.where(ServiceRow.active.is_(active))
        if q:
            stmt = stmt.where(ServiceRow.name.ilike(like_pattern(q), escape="\\"))
        with self._session() as s:
            rows, next_cursor = _KEYSET.page(s, stmt, cursor, limit)
            return [_record(r) for r in rows], next_cursor


def _apply(row: ServiceRow, changes: dict[str, Any]) -> None:
    """Copy the changes; a new price or duration is a new ``version`` of the offer."""
    for field in ("name", "active"):
        if field in changes:
            setattr(row, field, changes[field])
    versioned = False
    if "cost" in changes and Decimal(str(changes["cost"])) != row.cost:
        row.cost = Decimal(str(changes["cost"]))
        versioned = True
    if "duration_minutes" in changes and changes["duration_minutes"] != row.duration_minutes:
        row.duration_minutes = changes["duration_minutes"]
        versioned = True
    if versioned:
        row.version += 1


def _stretch_future_bookings(s: Session, row: ServiceRow) -> None:
    """Live future bookings of the service take the new duration (and fire an event)."""
    moved = s.execute(
        update(BookingRow)
        .where(
            BookingRow.service_id == row.id, _is_live(), BookingRow.starts_at > datetime.now(UTC)
        )
        .values(ends_at=BookingRow.starts_at + timedelta(minutes=row.duration_minutes))
        .returning(BookingRow.id, BookingRow.organization_id)
        .execution_options(synchronize_session=False)
    ).all()
    for booking_id, organization_id in moved:
        s.add(_outbox(booking_id, organization_id, "booking.rescheduled"))
