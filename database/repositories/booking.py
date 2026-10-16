"""Booking repository implementation.

ACID booking storage:

* ``add`` inserts the booking and its outbox event in ONE transaction;
* ``set_status`` / ``reschedule`` lock the row (``SELECT FOR UPDATE``) — an atomic
  state-machine step;
* overlap is guarded by the ``EXCLUDE USING gist`` constraint; a violation becomes
  ``SlotConflictError``.
"""
from __future__ import annotations

import dataclasses
import uuid
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from psycopg.errors import ExclusionViolation
from sqlalchemy import ColumnElement, Select, and_, func, or_, select, update
from sqlalchemy.orm import Session

from database.models.booking import BookingRow, DomainOutboxRow
from services.bookings.records import BookingFilter, BookingRecord, NewBooking, StatusChange
from services.bookings.repository import AbstractBookingRepository
from services.exceptions import NotFoundError, SlotConflictError, StateTransitionError
from services.pagination import DEFAULT_LIMIT

from .base import BaseSqlRepository, conflicts_on, to_record
from .outbox import outbox_event
from .paging import Keyset

CONFIRMATION_TIMEOUT = "confirmation_timeout"
WINDOW_ENDED = "The confirmation window for this booking has ended"
_KEYSET = Keyset(BookingRow.starts_at, BookingRow.id)


def _is_live() -> ColumnElement[bool]:
    """SQL predicate: the booking still blocks its slot.

    ``confirmed`` always does; ``held`` only until ``held_until``. The EXCLUDE
    constraint cannot reference ``now()``, so a stale ``held`` row keeps blocking at
    the storage level until its status is physically changed — see
    ``_expire_overlapping_holds`` — but it is already invisible to availability queries.
    """
    return or_(
        BookingRow.status == "confirmed",
        and_(BookingRow.status == "held", BookingRow.held_until >= func.now()),
    )


def _overlaps(starts_at: datetime, ends_at: datetime) -> ColumnElement[bool]:
    return and_(BookingRow.starts_at < ends_at, BookingRow.ends_at > starts_at)


def _outbox(row_id: uuid.UUID, organization_id: uuid.UUID, event_type: str) -> DomainOutboxRow:
    return outbox_event(
        aggregate_type="booking",
        aggregate_id=row_id,
        organization_id=organization_id,
        event_type=event_type,
        payload={"booking_id": str(row_id), "organization_id": str(organization_id)},
    )


def _system_cancel_values() -> dict[str, Any]:
    return {
        "status": "cancelled",
        "cancelled_at": func.now(),
        "cancelled_by": "system",
        "cancellation_reason": CONFIRMATION_TIMEOUT,
    }


def _slot_conflicts() -> Any:
    """Turn the EXCLUDE constraint violation into a domain error."""
    return conflicts_on(
        ExclusionViolation, lambda: SlotConflictError("Time slot is no longer available")
    )


class SqlBookingRepository(BaseSqlRepository, AbstractBookingRepository):
    # --- writes ---------------------------------------------------------
    def add(self, new: NewBooking) -> BookingRecord:
        row = _new_row(new)
        with _slot_conflicts(), self._transaction() as s:
            # A stale hold must never block a new booking, even if no
            # background job has expired it yet.
            self._expire_overlapping_holds(s, new.personnel_id, new.starts_at, new.ends_at)
            s.add(row)
            s.add(_outbox(new.id, new.organization_id, f"booking.{new.status}"))
            s.flush()
            return self._to_record(row)

    def set_status(self, booking_id: uuid.UUID, change: StatusChange) -> BookingRecord:
        """Confirming a ``held`` booking whose window has ended cancels it and fails with
        a conflict (the slot may already be offered to someone else)."""
        def apply(s: Session, row: BookingRow) -> None:
            if row.status not in change.allowed_from:
                raise StateTransitionError(f"Cannot change '{row.status}' to '{change.new_status}'")
            if change.new_status == "confirmed" and _hold_ran_out(row):
                raise _HoldRanOut
            _apply_status(row, change)
            s.add(_outbox(row.id, row.organization_id, f"booking.{change.new_status}"))

        return self._locked_step(booking_id, apply)

    def reschedule(
        self,
        booking_id: uuid.UUID,
        new_starts_at: datetime,
        new_ends_at: datetime,
        held_until: datetime | None = None,
    ) -> BookingRecord:
        def apply(s: Session, row: BookingRow) -> None:
            if row.status not in ("held", "confirmed"):
                raise StateTransitionError("Only active bookings can be rescheduled")
            if _hold_ran_out(row):
                raise _HoldRanOut
            self._expire_overlapping_holds(
                s, row.personnel_id, new_starts_at, new_ends_at, exclude_id=row.id
            )
            _move(row, new_starts_at, new_ends_at, held_until)
            s.add(_outbox(row.id, row.organization_id, "booking.rescheduled"))

        with _slot_conflicts():
            return self._locked_step(booking_id, apply)

    def _locked_step(
        self, booking_id: uuid.UUID, apply: Callable[[Session, BookingRow], None]
    ) -> BookingRecord:
        """Run *apply* on the locked row. A hold that ran out is cancelled and committed
        first; the conflict is raised afterwards so the cancellation is persisted."""
        with self._transaction() as s:
            row = s.get(BookingRow, booking_id, with_for_update=True)
            if row is None:
                raise NotFoundError("Booking not found")
            try:
                apply(s, row)
                ran_out = False
            except _HoldRanOut:
                _cancel_unconfirmed(s, row)
                ran_out = True
            s.flush()
            result = self._to_record(row)
        if ran_out:
            raise StateTransitionError(WINDOW_ENDED)
        return result

    # --- reads ----------------------------------------------------------
    def get(self, booking_id: uuid.UUID) -> BookingRecord | None:
        with self._session() as s:
            row = s.get(BookingRow, booking_id)
            return self._to_record(row) if row is not None else None

    def list_all(
        self, where: BookingFilter, cursor: str | None = None, limit: int = DEFAULT_LIMIT
    ) -> tuple[list[BookingRecord], str | None]:
        """Bookings in calendar order (by start time), keyset-paginated on ``(starts_at, id)``."""
        stmt = _filtered(select(BookingRow), where)
        with self._session() as s:
            rows, next_cursor = _KEYSET.page(s, stmt, cursor, limit)
            return [self._to_record(r) for r in rows], next_cursor

    def get_occupied_intervals(
        self,
        personnel_ids: list[uuid.UUID],
        starts_at: datetime,
        ends_at: datetime,
        exclude_booking_id: uuid.UUID | None = None,
    ) -> dict[uuid.UUID, list[tuple[datetime, datetime]]]:
        """Live booking windows of several masters in one round trip
        (``ix_bookings_active_personnel_window`` serves an index-only scan)."""
        if not personnel_ids:
            return {}
        stmt = select(BookingRow.personnel_id, BookingRow.starts_at, BookingRow.ends_at).where(
            BookingRow.personnel_id.in_(personnel_ids), _is_live(), _overlaps(starts_at, ends_at)
        )
        if exclude_booking_id is not None:
            stmt = stmt.where(BookingRow.id != exclude_booking_id)
        intervals: dict[uuid.UUID, list[tuple[datetime, datetime]]] = defaultdict(list)
        with self._session() as s:
            for pid, b_start, b_end in s.execute(stmt).all():
                intervals[pid].append((b_start, b_end))
        return dict(intervals)

    def list_confirmed_starting_between(
        self,
        after: datetime,
        until: datetime,
        *,
        cursor: tuple[datetime, uuid.UUID] | None = None,
        limit: int = 200,
    ) -> list[BookingRecord]:
        """Confirmed bookings with ``after < starts_at <= until``, keyset-paged."""
        stmt = select(BookingRow).where(
            BookingRow.status == "confirmed",
            BookingRow.starts_at > after,
            BookingRow.starts_at <= until,
        )
        if cursor is not None:
            start, row_id = cursor
            later = and_(BookingRow.starts_at == start, BookingRow.id > row_id)
            stmt = stmt.where(or_(BookingRow.starts_at > start, later))
        stmt = stmt.order_by(BookingRow.starts_at, BookingRow.id).limit(limit)
        with self._session() as s:
            return [self._to_record(r) for r in s.execute(stmt).scalars().all()]

    # --- background job -------------------------------------------------
    def expire_stale_holds(self, limit: int = 500) -> int:
        """Cancel up to *limit* ``held`` bookings whose confirmation window ended.

        ``SKIP LOCKED`` leaves rows that a concurrent confirm / reschedule is working
        on to that request; they are picked up by the next run if still stale.
        """
        with self._transaction() as s:
            stale = s.execute(
                select(BookingRow.id, BookingRow.organization_id)
                .where(BookingRow.status == "held", BookingRow.held_until < func.now())
                .order_by(BookingRow.held_until)
                .limit(limit)
                .with_for_update(skip_locked=True)
            ).all()
            if stale:
                ids = [booking_id for booking_id, _ in stale]
                s.execute(_system_cancel(BookingRow.id.in_(ids)))
                s.add_all(_outbox(bid, org, "booking.cancelled") for bid, org in stale)
            return len(stale)

    @staticmethod
    def _expire_overlapping_holds(
        s: Session,
        personnel_id: uuid.UUID,
        starts_at: datetime,
        ends_at: datetime,
        exclude_id: uuid.UUID | None = None,
    ) -> None:
        """Cancel timed-out holds of *personnel_id* overlapping the window, inside the
        caller's transaction, so the EXCLUDE constraint never trips over them."""
        where = and_(
            BookingRow.personnel_id == personnel_id,
            BookingRow.status == "held",
            BookingRow.held_until < func.now(),
            _overlaps(starts_at, ends_at),
        )
        if exclude_id is not None:
            where = and_(where, BookingRow.id != exclude_id)
        stmt = _system_cancel(where).returning(BookingRow.id, BookingRow.organization_id)
        for booking_id, organization_id in s.execute(stmt).all():
            s.add(_outbox(booking_id, organization_id, "booking.cancelled"))

    @staticmethod
    def _to_record(r: BookingRow) -> BookingRecord:
        return to_record(
            BookingRecord, r, start=r.starts_at, end=r.ends_at, price_amount=float(r.price_amount)
        )


class _HoldRanOut(Exception):
    """Internal signal: the ``held`` booking's confirmation window has ended."""


def _system_cancel(where: ColumnElement[bool]) -> Any:
    return (
        update(BookingRow)
        .where(where)
        .values(**_system_cancel_values())
        .execution_options(synchronize_session=False)
    )


def _filtered(stmt: Select[Any], where: BookingFilter) -> Select[Any]:
    conditions = [
        (where.organization_id, lambda v: BookingRow.organization_id == v),
        (where.customer_id, lambda v: BookingRow.customer_id == v),
        (where.personnel_id, lambda v: BookingRow.personnel_id == v),
        (where.statuses or None, lambda v: BookingRow.status.in_(list(v))),
        (where.starts_from, lambda v: BookingRow.starts_at >= v),
        (where.starts_to, lambda v: BookingRow.starts_at < v),
    ]
    for value, condition in conditions:
        if value is not None:
            stmt = stmt.where(condition(value))
    return stmt


def _new_row(new: NewBooking) -> BookingRow:
    """``NewBooking`` and ``BookingPayment`` fields are named like the columns."""
    fields = {f.name: getattr(new, f.name) for f in dataclasses.fields(new) if f.name != "payment"}
    return BookingRow(**fields, **dataclasses.asdict(new.payment))


def _hold_ran_out(row: BookingRow) -> bool:
    now = datetime.now(UTC)
    return row.status == "held" and row.held_until is not None and row.held_until < now


def _apply_status(row: BookingRow, change: StatusChange) -> None:
    now = datetime.now(UTC)
    if change.require_started and now < row.starts_at:
        raise StateTransitionError(f"Cannot mark a booking '{change.new_status}' before it starts")
    row.status = change.new_status
    if change.new_status == "completed":
        row.completed_at = now
    if change.new_status == "cancelled":
        row.cancelled_at = now
        row.cancelled_by = change.cancelled_by
        row.cancellation_reason = change.reason


def _move(
    row: BookingRow, starts_at: datetime, ends_at: datetime, held_until: datetime | None
) -> None:
    row.starts_at = starts_at
    row.ends_at = ends_at
    if row.status == "held" and held_until is not None:
        row.held_until = held_until


def _cancel_unconfirmed(s: Session, row: BookingRow) -> None:
    """The admin did not confirm in time: cancel, do not mark ``expired``."""
    row.status = "cancelled"
    row.cancelled_at = datetime.now(UTC)
    row.cancelled_by = "system"
    row.cancellation_reason = CONFIRMATION_TIMEOUT
    s.add(_outbox(row.id, row.organization_id, "booking.cancelled"))
