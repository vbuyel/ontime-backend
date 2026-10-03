"""Booking repository implementation."""
from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal

from psycopg.errors import ExclusionViolation
from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError

from database.models.booking import BookingRow, DomainOutboxRow
from services.exceptions import (
    NotFoundError,
    SlotConflictError,
    StateTransitionError,
)
from services.pagination import DEFAULT_LIMIT, clamp_limit, decode_cursor, encode_cursor

from .base import BaseSqlRepository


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
    ) -> dict:
        row = BookingRow(
            id=booking_id,
            organization_id=organization_id,
            customer_id=customer_id,
            service_id=service_id,
            personnel_id=personnel_id,
            starts_at=starts_at,
            ends_at=ends_at,
            status=initial_status,
            price_amount=price_amount,
            price_currency=price_currency,
            service_version=service_version,
        )
        outbox = DomainOutboxRow(
            id=uuid.uuid4(),
            organization_id=organization_id,
            aggregate_type="booking",
            aggregate_id=booking_id,
            event_type=f"booking.{initial_status}",
            payload={
                "booking_id": str(booking_id),
                "organization_id": str(organization_id),
            },
        )
        try:
            with self._transaction() as s:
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
    ) -> tuple[list[dict], str | None]:
        limit_val = clamp_limit(limit)
        stmt = select(BookingRow)

        if organization_id is not None:
            stmt = stmt.where(BookingRow.organization_id == organization_id)
        if customer_id is not None:
            stmt = stmt.where(BookingRow.customer_id == customer_id)
        if personnel_id is not None:
            stmt = stmt.where(BookingRow.personnel_id == personnel_id)

        if cursor:
            cursor_ts, cursor_id = decode_cursor(cursor)
            stmt = stmt.where(
                or_(
                    BookingRow.created_at > cursor_ts,
                    and_(
                        BookingRow.created_at == cursor_ts,
                        BookingRow.id > cursor_id,
                    ),
                )
            )

        stmt = stmt.order_by(BookingRow.created_at.asc(), BookingRow.id.asc()).limit(
            limit_val + 1
        )

        with self._session() as s:
            rows = list(s.execute(stmt).scalars().all())

            next_cursor = None
            if len(rows) > limit_val:
                items = rows[:limit_val]
                next_cursor = encode_cursor(items[-1].created_at, items[-1].id)
            else:
                items = rows

            return [self._to_dict(r) for r in items], next_cursor

    def set_status(
        self,
        booking_id: uuid.UUID,
        new_status: str,
        allowed_from: set[str],
    ) -> dict:
        """
        Atomic check-and-set with pessimistic lock (SELECT FOR UPDATE).

        Verifies the current status is in *allowed_from* before transitioning —
        concurrent requests will block until the lock is released, preventing
        split-brain state machines.
        """
        with self._transaction() as s:
            row = s.get(BookingRow, booking_id, with_for_update=True)
            if row is None:
                raise NotFoundError("Booking not found")
            if row.status not in allowed_from:
                raise StateTransitionError(
                    f"Cannot change '{row.status}' to '{new_status}'"
                )
            row.status = new_status
            if new_status == "completed":
                row.completed_at = datetime.now(UTC)
            s.add(
                DomainOutboxRow(
                    id=uuid.uuid4(),
                    organization_id=row.organization_id,
                    aggregate_type="booking",
                    aggregate_id=row.id,
                    event_type=f"booking.{new_status}",
                    payload={
                        "booking_id": str(row.id),
                        "organization_id": str(row.organization_id),
                    },
                )
            )
            s.flush()
            return self._to_dict(row)

    def reschedule(
        self,
        booking_id: uuid.UUID,
        new_starts_at: datetime,
        new_ends_at: datetime,
    ) -> dict:
        with self._transaction() as s:
            row = s.get(BookingRow, booking_id, with_for_update=True)
            if row is None:
                raise NotFoundError("Booking not found")
            row.starts_at = new_starts_at
            row.ends_at = new_ends_at
            s.add(
                DomainOutboxRow(
                    id=uuid.uuid4(),
                    organization_id=row.organization_id,
                    aggregate_type="booking",
                    aggregate_id=row.id,
                    event_type="booking.rescheduled",
                    payload={
                        "booking_id": str(row.id),
                        "organization_id": str(row.organization_id),
                    },
                )
            )
            s.flush()
            return self._to_dict(row)

    def is_occupied(
        self,
        personnel_id: uuid.UUID,
        starts_at: datetime,
        ends_at: datetime,
        exclude_booking_id: uuid.UUID | None = None,
    ) -> bool:
        """
        Check for any active (held/confirmed) booking that overlaps the window.

        Uses a SQL query with an indexed range predicate — O(log n) vs the
        previous O(n) in-memory scan.
        """
        with self._session() as s:
            conditions = [
                BookingRow.personnel_id == personnel_id,
                BookingRow.status.in_(["held", "confirmed"]),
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
    ) -> dict[uuid.UUID, list[tuple[datetime, datetime]]]:
        """
        Batch query to retrieve all active (held/confirmed) booking windows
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
                    BookingRow.status.in_(["held", "confirmed"]),
                    BookingRow.starts_at < ends_at,
                    BookingRow.ends_at > starts_at,
                )
            )
            rows = s.execute(stmt).all()
            intervals: dict[uuid.UUID, list[tuple[datetime, datetime]]] = defaultdict(list)
            for pid, b_start, b_end in rows:
                intervals[pid].append((b_start, b_end))
            return dict(intervals)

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
            "price_amount": float(r.price_amount),
            "price_currency": r.price_currency,
            "created_at": r.created_at,
        }
