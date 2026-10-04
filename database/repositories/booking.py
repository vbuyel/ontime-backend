"""Booking repository implementation."""
from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal

from psycopg.errors import ExclusionViolation
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database.models.booking import BookingRow, DomainOutboxRow
from services.exceptions import (
    NotFoundError,
    SlotConflictError,
    StateTransitionError,
)
from services.pagination import DEFAULT_LIMIT, clamp_limit, decode_cursor, encode_cursor

from .base import BaseSqlRepository
from .outbox import outbox_event


def _is_live():
    """SQL predicate: the booking still blocks its slot.

    ``confirmed`` always does; ``held`` only until ``held_until``. The EXCLUDE
    constraint cannot reference ``now()``, so a stale ``held`` row keeps blocking at
    the storage level until its status is physically changed — see
    ``_expire_stale_holds`` — but it is already invisible to availability queries.
    """
    return or_(
        BookingRow.status == "confirmed",
        and_(BookingRow.status == "held", BookingRow.held_until >= func.now()),
    )


_CONFIRMATION_TIMEOUT = "confirmation_timeout"


def _outbox(row_id: uuid.UUID, organization_id: uuid.UUID, event_type: str) -> DomainOutboxRow:
    return outbox_event(
        aggregate_type="booking",
        aggregate_id=row_id,
        organization_id=organization_id,
        event_type=event_type,
        payload={"booking_id": str(row_id), "organization_id": str(organization_id)},
    )


class SqlBookingRepository(BaseSqlRepository):
    """
    ACID booking storage.

    add()        — inserts booking + outbox event in ONE transaction.
    set_status() — SELECT FOR UPDATE then UPDATE; atomic state-machine step.
    is_occupied()— SQL overlap query (replaces O(n) in-memory scan).
    list_all()   — multi-tenant scoped + keyset paginated (O(log n)).
    """

    def add(
        self,
        booking_id: uuid.UUID,
        organization_id: uuid.UUID,
        customer_id: uuid.UUID,
        service_id: uuid.UUID,
        personnel_id: uuid.UUID,
        starts_at: datetime,
        ends_at: datetime,
        price_amount: Decimal | float,
        price_currency: str,
        service_version: int,
        initial_status: str = "held",
        held_until: datetime | None = None,
        payment: dict | None = None,
    ) -> dict:
        payment = payment or {}
        row = BookingRow(
            payment_type=payment["payment_type"],
            service_amount=payment.get("service_amount", price_amount),
            platform_fee_amount=payment.get("platform_fee_amount", Decimal("0")),
            total_amount=payment.get("total_amount", price_amount),
            payment_status=payment.get("payment_status", "not_required"),
            remember_card=payment.get("remember_card", False),
            id=booking_id,
            organization_id=organization_id,
            customer_id=customer_id,
            service_id=service_id,
            personnel_id=personnel_id,
            starts_at=starts_at,
            ends_at=ends_at,
            status=initial_status,
            held_until=held_until,
            price_amount=price_amount,
            price_currency=price_currency,
            service_version=service_version,
        )
        outbox = _outbox(booking_id, organization_id, f"booking.{initial_status}")
        try:
            with self._transaction() as s:
                # A stale hold must never block a new booking, even if no
                # background job has expired it yet.
                self._expire_stale_holds(s, personnel_id, starts_at, ends_at)
                # Both rows committed atomically — the ACID guarantee.
                s.add(row)
                s.add(outbox)
                s.flush()
                return self._to_dict(row)
        except IntegrityError as exc:
            if isinstance(exc.orig, ExclusionViolation):
                raise SlotConflictError("Time slot is no longer available") from exc
            raise

    def get(self, booking_id: uuid.UUID) -> dict | None:
        with self._session() as s:
            row = s.get(BookingRow, booking_id)
            if row is None:
                return None
            return self._to_dict(row)

    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
        customer_id: uuid.UUID | None = None,
        personnel_id: uuid.UUID | None = None,
        statuses: Sequence[str] | None = None,
        starts_from: datetime | None = None,
        starts_to: datetime | None = None,
    ) -> tuple[list[dict], str | None]:
        """Bookings ordered by start time (the calendar order), keyset-paginated.

        ``starts_from`` is inclusive, ``starts_to`` exclusive. The cursor carries
        ``(starts_at, id)``, matching the sort order; ``ix_bookings_org_start`` /
        ``ix_bookings_personnel_start`` / ``ix_bookings_customer_start`` serve the scan.
        """
        limit_val = clamp_limit(limit)
        stmt = select(BookingRow)

        if organization_id is not None:
            stmt = stmt.where(BookingRow.organization_id == organization_id)
        if customer_id is not None:
            stmt = stmt.where(BookingRow.customer_id == customer_id)
        if personnel_id is not None:
            stmt = stmt.where(BookingRow.personnel_id == personnel_id)
        if statuses:
            stmt = stmt.where(BookingRow.status.in_(list(statuses)))
        if starts_from is not None:
            stmt = stmt.where(BookingRow.starts_at >= starts_from)
        if starts_to is not None:
            stmt = stmt.where(BookingRow.starts_at < starts_to)

        if cursor:
            cursor_ts, cursor_id = decode_cursor(cursor)
            stmt = stmt.where(
                or_(
                    BookingRow.starts_at > cursor_ts,
                    and_(
                        BookingRow.starts_at == cursor_ts,
                        BookingRow.id > cursor_id,
                    ),
                )
            )

        stmt = stmt.order_by(BookingRow.starts_at.asc(), BookingRow.id.asc()).limit(
            limit_val + 1
        )

        with self._session() as s:
            rows = list(s.execute(stmt).scalars().all())

            next_cursor = None
            if len(rows) > limit_val:
                items = rows[:limit_val]
                next_cursor = encode_cursor(items[-1].starts_at, items[-1].id)
            else:
                items = rows

            return [self._to_dict(r) for r in items], next_cursor

    def set_status(
        self,
        booking_id: uuid.UUID,
        new_status: str,
        allowed_from: set[str],
        *,
        require_started: bool = False,
        cancelled_by: str | None = None,
        cancellation_reason: str | None = None,
    ) -> dict:
        """
        Atomic check-and-set with pessimistic lock (SELECT FOR UPDATE).

        Verifies the current status is in *allowed_from* before transitioning —
        concurrent requests will block until the lock is released, preventing
        split-brain state machines.

        * ``require_started`` — outcomes such as ``completed`` / ``no_show`` are only
          valid once the appointment has begun;
        * confirming a ``held`` booking whose confirmation window has ended cancels
          it and fails with a conflict (the slot may already be offered to someone else).
        """
        now = datetime.now(UTC)
        hold_expired = False
        with self._transaction() as s:
            row = s.get(BookingRow, booking_id, with_for_update=True)
            if row is None:
                raise NotFoundError("Booking not found")
            if row.status not in allowed_from:
                raise StateTransitionError(
                    f"Cannot change '{row.status}' to '{new_status}'"
                )
            if new_status == "confirmed" and self._hold_ran_out(row, now):
                _cancel_unconfirmed(row, now)
                s.add(_outbox(row.id, row.organization_id, "booking.cancelled"))
                hold_expired = True
            else:
                if require_started and now < row.starts_at:
                    raise StateTransitionError(
                        f"Cannot mark a booking '{new_status}' before it starts"
                    )
                row.status = new_status
                if new_status == "completed":
                    row.completed_at = now
                if new_status == "cancelled":
                    row.cancelled_at = now
                    row.cancelled_by = cancelled_by
                    row.cancellation_reason = cancellation_reason
                s.add(_outbox(row.id, row.organization_id, f"booking.{new_status}"))
            s.flush()
            result = self._to_dict(row)

        if hold_expired:
            # Raised after the commit so the cancellation is persisted.
            raise StateTransitionError("The confirmation window for this booking has ended")
        return result

    def reschedule(
        self,
        booking_id: uuid.UUID,
        new_starts_at: datetime,
        new_ends_at: datetime,
        held_until: datetime | None = None,
    ) -> dict:
        hold_expired = False
        try:
            with self._transaction() as s:
                row = s.get(BookingRow, booking_id, with_for_update=True)
                if row is None:
                    raise NotFoundError("Booking not found")
                if row.status not in ("held", "confirmed"):
                    raise StateTransitionError("Only active bookings can be rescheduled")
                now = datetime.now(UTC)
                if self._hold_ran_out(row, now):
                    _cancel_unconfirmed(row, now)
                    s.add(_outbox(row.id, row.organization_id, "booking.cancelled"))
                    hold_expired = True
                else:
                    self._expire_stale_holds(
                        s, row.personnel_id, new_starts_at, new_ends_at, exclude_id=row.id
                    )
                    row.starts_at = new_starts_at
                    row.ends_at = new_ends_at
                    if row.status == "held" and held_until is not None:
                        row.held_until = held_until
                    s.add(_outbox(row.id, row.organization_id, "booking.rescheduled"))
                s.flush()
                result = self._to_dict(row)
        except IntegrityError as exc:
            if isinstance(exc.orig, ExclusionViolation):
                raise SlotConflictError("Time slot is no longer available") from exc
            raise

        if hold_expired:
            raise StateTransitionError("The confirmation window for this booking has ended")
        return result

    def is_occupied(
        self,
        personnel_id: uuid.UUID,
        starts_at: datetime,
        ends_at: datetime,
        exclude_booking_id: uuid.UUID | None = None,
    ) -> bool:
        """
        Check for any live (confirmed / unexpired held) booking overlapping the window.

        Uses a SQL query with an indexed range predicate — O(log n) vs the
        previous O(n) in-memory scan.
        """
        with self._session() as s:
            conditions = [
                BookingRow.personnel_id == personnel_id,
                _is_live(),
                BookingRow.starts_at < ends_at,
                BookingRow.ends_at > starts_at,
            ]
            if exclude_booking_id is not None:
                conditions.append(BookingRow.id != exclude_booking_id)
            result = s.execute(
                select(BookingRow.id).where(and_(*conditions)).limit(1)
            ).scalar_one_or_none()
            return result is not None

    def get_occupied_intervals(
        self,
        personnel_ids: list[uuid.UUID],
        starts_at: datetime,
        ends_at: datetime,
        exclude_booking_id: uuid.UUID | None = None,
    ) -> dict[uuid.UUID, list[tuple[datetime, datetime]]]:
        """
        Batch query to retrieve all live (confirmed / unexpired held) booking windows
        for multiple personnel within a given time range in a single DB round trip.
        Uses ix_bookings_active_personnel_window for an Index Only Scan.
        """
        if not personnel_ids:
            return {}
        with self._session() as s:
            stmt = (
                select(
                    BookingRow.personnel_id,
                    BookingRow.starts_at,
                    BookingRow.ends_at,
                )
                .where(
                    BookingRow.personnel_id.in_(personnel_ids),
                    _is_live(),
                    BookingRow.starts_at < ends_at,
                    BookingRow.ends_at > starts_at,
                )
            )
            if exclude_booking_id is not None:
                stmt = stmt.where(BookingRow.id != exclude_booking_id)
            rows = s.execute(stmt).all()
            intervals: dict[uuid.UUID, list[tuple[datetime, datetime]]] = defaultdict(list)
            for pid, b_start, b_end in rows:
                intervals[pid].append((b_start, b_end))
            return dict(intervals)

    # ------------------------------------------------------------------
    # Background jobs
    # ------------------------------------------------------------------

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
            if not stale:
                return 0
            s.execute(
                update(BookingRow)
                .where(BookingRow.id.in_([booking_id for booking_id, _ in stale]))
                .values(
                    status="cancelled",
                    cancelled_at=func.now(),
                    cancelled_by="system",
                    cancellation_reason=_CONFIRMATION_TIMEOUT,
                )
                .execution_options(synchronize_session=False)
            )
            for booking_id, organization_id in stale:
                s.add(_outbox(booking_id, organization_id, "booking.cancelled"))
            return len(stale)

    def list_confirmed_starting_between(
        self,
        after: datetime,
        until: datetime,
        *,
        cursor: tuple[datetime, uuid.UUID] | None = None,
        limit: int = 200,
    ) -> list[dict]:
        """Confirmed bookings with ``after < starts_at <= until``, keyset-paged."""
        stmt = select(BookingRow).where(
            BookingRow.status == "confirmed",
            BookingRow.starts_at > after,
            BookingRow.starts_at <= until,
        )
        if cursor is not None:
            cursor_start, cursor_id = cursor
            stmt = stmt.where(
                or_(
                    BookingRow.starts_at > cursor_start,
                    and_(BookingRow.starts_at == cursor_start, BookingRow.id > cursor_id),
                )
            )
        stmt = stmt.order_by(BookingRow.starts_at, BookingRow.id).limit(limit)
        with self._session() as s:
            return [self._to_dict(r) for r in s.execute(stmt).scalars().all()]

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _hold_ran_out(row: BookingRow, now: datetime) -> bool:
        return row.status == "held" and row.held_until is not None and row.held_until < now

    @staticmethod
    def _expire_stale_holds(
        s: Session,
        personnel_id: uuid.UUID,
        starts_at: datetime,
        ends_at: datetime,
        exclude_id: uuid.UUID | None = None,
    ) -> None:
        """Cancel ``held`` bookings of *personnel_id* that overlap the window and timed out.

        Runs inside the caller's transaction, right before the insert / move, so the
        EXCLUDE constraint never trips over a hold whose confirmation window has ended.
        """
        stmt = (
            update(BookingRow)
            .where(
                BookingRow.personnel_id == personnel_id,
                BookingRow.status == "held",
                BookingRow.held_until < func.now(),
                BookingRow.starts_at < ends_at,
                BookingRow.ends_at > starts_at,
            )
            .values(
                status="cancelled",
                cancelled_at=func.now(),
                cancelled_by="system",
                cancellation_reason=_CONFIRMATION_TIMEOUT,
            )
            .returning(BookingRow.id, BookingRow.organization_id)
            .execution_options(synchronize_session=False)
        )
        if exclude_id is not None:
            stmt = stmt.where(BookingRow.id != exclude_id)
        for booking_id, organization_id in s.execute(stmt).all():
            s.add(_outbox(booking_id, organization_id, "booking.cancelled"))

    @staticmethod
    def _to_dict(r: BookingRow) -> dict:
        return {
            "id": r.id,
            "organization_id": r.organization_id,
            "customer_id": r.customer_id,
            "service_id": r.service_id,
            "personnel_id": r.personnel_id,
            "start": r.starts_at,
            "end": r.ends_at,
            "status": r.status,
            "held_until": r.held_until,
            "cancelled_at": r.cancelled_at,
            "cancelled_by": r.cancelled_by,
            "cancellation_reason": r.cancellation_reason,
            "price_amount": float(r.price_amount),
            "payment_type": r.payment_type,
            "service_amount": r.service_amount,
            "platform_fee_amount": r.platform_fee_amount,
            "total_amount": r.total_amount,
            "payment_status": r.payment_status,
            "remember_card": r.remember_card,
            "price_currency": r.price_currency,
            "created_at": r.created_at,
        }


def _cancel_unconfirmed(row: BookingRow, now: datetime) -> None:
    """The admin did not confirm in time: cancel, do not mark ``expired``."""
    row.status = "cancelled"
    row.cancelled_at = now
    row.cancelled_by = "system"
    row.cancellation_reason = _CONFIRMATION_TIMEOUT
