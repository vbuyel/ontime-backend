"""
Concrete PostgreSQL repository implementations.

Architecture (SOLID):
- SRP  — one repository class per aggregate root.
- OCP  — services depend on abstract Protocol types; swap implementations freely.
- LSP  — every concrete repo is substitutable for its protocol.
- ISP  — each protocol exposes only the methods its consumer needs.
- DIP  — service modules import no SQLAlchemy; they receive repo instances.

ACID guarantees:
- Write methods use `session.begin()` so each operation is committed or rolled back atomically.
- BookingRepository.add() inserts the booking row and a DomainOutbox event in ONE transaction.
- BookingRepository.set_status() uses SELECT … FOR UPDATE to prevent concurrent state-machine races.
- The DB-level EXCLUDE USING gist constraint on `bookings` is the final safety net for overlaps.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from time import time as _time
from datetime import time

from fastapi import HTTPException
from psycopg.errors import ExclusionViolation, UniqueViolation
from sqlalchemy import and_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from .models import (
    AuditLogRow,
    BookingRow,
    CalendarSyncRow,
    CustomerRow,
    DomainOutboxRow,
    NotificationRow,
    OrganizationRow,
    PersonnelRow,
    PersonnelServiceRow,
    ServiceRow,
    WorkingHoursRow,
)

# ---------------------------------------------------------------------------
# Type alias
# ---------------------------------------------------------------------------

SessionMaker = sessionmaker[Session]

# ---------------------------------------------------------------------------
# Organization repository
# ---------------------------------------------------------------------------


class SqlOrganizationRepository:
    """
    ISP: exposes add / get / list_all — exactly what OrganizationService needs.
    """

    def __init__(self, session_factory: SessionMaker) -> None:
        self._sf = session_factory

    # --- write ---

    def add(self, organization_id: uuid.UUID, name: str, timezone_: str) -> dict:
        row = OrganizationRow(id=organization_id, name=name, timezone=timezone_)
        with self._sf() as s:
            with s.begin():
                s.add(row)
                s.flush()
                return {"id": row.id, "name": row.name, "timezone": row.timezone}

    # --- read ---

    def get(self, item_id: uuid.UUID) -> dict | None:
        with self._sf() as s:
            row = s.get(OrganizationRow, item_id)
            if row is None:
                return None
            return {"id": row.id, "name": row.name, "timezone": row.timezone}

    def list_all(self) -> list[dict]:
        with self._sf() as s:
            rows = s.execute(select(OrganizationRow)).scalars().all()
            return [{"id": r.id, "name": r.name, "timezone": r.timezone} for r in rows]


# ---------------------------------------------------------------------------
# Service (Catalog) repository
# ---------------------------------------------------------------------------


class SqlServiceRepository:
    """Storage for offered services in the catalog."""

    def __init__(self, session_factory: SessionMaker) -> None:
        self._sf = session_factory

    def add(
        self,
        service_id: uuid.UUID,
        organization_id: uuid.UUID,
        name: str,
        duration_minutes: int,
        cost: Decimal,
        currency: str,
    ) -> dict:
        row = ServiceRow(
            id=service_id,
            organization_id=organization_id,
            name=name,
            duration_minutes=duration_minutes,
            cost=cost,
            currency=currency,
            version=1,
            active=True,
        )
        with self._sf() as s:
            with s.begin():
                s.add(row)
                s.flush()
                return self._to_dict(row)

    def get(self, item_id: uuid.UUID) -> dict | None:
        with self._sf() as s:
            row = s.get(ServiceRow, item_id)
            if row is None:
                return None
            return self._to_dict(row)

    def list_all(self) -> list[dict]:
        with self._sf() as s:
            rows = s.execute(select(ServiceRow)).scalars().all()
            return [self._to_dict(r) for r in rows]

    @staticmethod
    def _to_dict(r: ServiceRow) -> dict:
        return {
            "id": r.id,
            "organization_id": r.organization_id,
            "name": r.name,
            "duration_minutes": r.duration_minutes,
            "cost": float(r.cost),
            "currency": r.currency,
            "version": r.version,
            "active": r.active,
        }


# ---------------------------------------------------------------------------
# Customer repository
# ---------------------------------------------------------------------------


class SqlCustomerRepository:
    """Storage for customer profiles."""

    def __init__(self, session_factory: SessionMaker) -> None:
        self._sf = session_factory

    def add(
        self,
        customer_id: uuid.UUID,
        first_name: str,
        last_name: str,
        phone: str,
        email: str | None,
    ) -> dict:
        row = CustomerRow(
            id=customer_id,
            first_name=first_name,
            last_name=last_name,
            phone=phone,
            email=email,
        )
        try:
            with self._sf() as s:
                with s.begin():
                    s.add(row)
                    s.flush()
                    return self._to_dict(row)
        except IntegrityError as exc:
            if isinstance(exc.orig, UniqueViolation):
                raise HTTPException(409, "A customer with this phone already exists")
            raise

    def get(self, item_id: uuid.UUID) -> dict | None:
        with self._sf() as s:
            row = s.get(CustomerRow, item_id)
            if row is None:
                return None
            return self._to_dict(row)

    def list_all(self) -> list[dict]:
        with self._sf() as s:
            rows = s.execute(select(CustomerRow)).scalars().all()
            return [self._to_dict(r) for r in rows]

    @staticmethod
    def _to_dict(r: CustomerRow) -> dict:
        return {
            "id": r.id,
            "first_name": r.first_name,
            "last_name": r.last_name,
            "phone": r.phone,
            "email": r.email,
        }


# ---------------------------------------------------------------------------
# Personnel repository
# ---------------------------------------------------------------------------


class SqlPersonnelRepository:
    """
    Storage for staff/resource records.

    Working hours are stored per-weekday in `working_hours`.
    When creating a personnel member, Mon–Fri rows are inserted automatically
    using the supplied work_start / work_end times.
    """

    def __init__(self, session_factory: SessionMaker) -> None:
        self._sf = session_factory

    def add(
        self,
        personnel_id: uuid.UUID,
        organization_id: uuid.UUID,
        name: str,
        service_ids: set[uuid.UUID],
        work_start: time,
        work_end: time,
    ) -> dict:
        row = PersonnelRow(
            id=personnel_id,
            organization_id=organization_id,
            name=name,
            bio="",
        )
        with self._sf() as s:
            with s.begin():
                s.add(row)
                s.flush()

                # Create Mon–Fri (0–4) working hour records.
                for weekday in range(5):
                    s.add(
                        WorkingHoursRow(
                            id=uuid.uuid4(),
                            personnel_id=personnel_id,
                            weekday=weekday,
                            work_start=work_start,
                            work_end=work_end,
                        )
                    )

                # Link personnel to services (same org, validated by composite FK).
                for sid in service_ids:
                    s.add(
                        PersonnelServiceRow(
                            organization_id=organization_id,
                            personnel_id=personnel_id,
                            service_id=sid,
                        )
                    )

                sids = list(service_ids)
                return self._make_dict(row, work_start, work_end, sids)

    def get(self, item_id: uuid.UUID) -> dict | None:
        with self._sf() as s:
            row = s.get(PersonnelRow, item_id)
            if row is None:
                return None
            hours = s.execute(
                select(WorkingHoursRow)
                .where(WorkingHoursRow.personnel_id == item_id)
                .order_by(WorkingHoursRow.weekday)
                .limit(1)
            ).scalar_one_or_none()
            sids = s.execute(
                select(PersonnelServiceRow.service_id).where(
                    PersonnelServiceRow.personnel_id == item_id
                )
            ).scalars().all()
            work_start = hours.work_start if hours else time(9, 0)
            work_end = hours.work_end if hours else time(17, 0)
            return self._make_dict(row, work_start, work_end, list(sids))

    def list_all(self) -> list[dict]:
        with self._sf() as s:
            rows = s.execute(select(PersonnelRow)).scalars().all()
            result = []
            for row in rows:
                hours = s.execute(
                    select(WorkingHoursRow)
                    .where(WorkingHoursRow.personnel_id == row.id)
                    .order_by(WorkingHoursRow.weekday)
                    .limit(1)
                ).scalar_one_or_none()
                sids = s.execute(
                    select(PersonnelServiceRow.service_id).where(
                        PersonnelServiceRow.personnel_id == row.id
                    )
                ).scalars().all()
                work_start = hours.work_start if hours else time(9, 0)
                work_end = hours.work_end if hours else time(17, 0)
                result.append(self._make_dict(row, work_start, work_end, list(sids)))
            return result

    def eligible(self, service_id: uuid.UUID, day: date | None = None) -> list[dict]:
        """
        Return personnel eligible for the given service.

        When *day* is provided the result is further filtered to those who have
        working hours defined for that weekday, and the dict is populated with
        the day-specific work_start / work_end.
        """
        with self._sf() as s:
            # All personnel linked to this service.
            personnel_ids = s.execute(
                select(PersonnelServiceRow.personnel_id).where(
                    PersonnelServiceRow.service_id == service_id
                )
            ).scalars().all()

            result = []
            for pid in personnel_ids:
                row = s.get(PersonnelRow, pid)
                if row is None:
                    continue

                if day is not None:
                    weekday = day.weekday()
                    hours = s.execute(
                        select(WorkingHoursRow).where(
                            and_(
                                WorkingHoursRow.personnel_id == pid,
                                WorkingHoursRow.weekday == weekday,
                            )
                        )
                    ).scalar_one_or_none()
                    if hours is None:
                        # Not available this weekday — skip.
                        continue
                    work_start = hours.work_start
                    work_end = hours.work_end
                else:
                    hours = s.execute(
                        select(WorkingHoursRow)
                        .where(WorkingHoursRow.personnel_id == pid)
                        .limit(1)
                    ).scalar_one_or_none()
                    work_start = hours.work_start if hours else time(9, 0)
                    work_end = hours.work_end if hours else time(17, 0)

                sids = s.execute(
                    select(PersonnelServiceRow.service_id).where(
                        PersonnelServiceRow.personnel_id == pid
                    )
                ).scalars().all()
                result.append(self._make_dict(row, work_start, work_end, list(sids)))
            return result

    @staticmethod
    def _make_dict(
        row: PersonnelRow,
        work_start: time,
        work_end: time,
        service_ids: list[uuid.UUID],
    ) -> dict:
        return {
            "id": row.id,
            "organization_id": row.organization_id,
            "name": row.name,
            "service_ids": {str(sid) for sid in service_ids},
            "work_start": work_start,
            "work_end": work_end,
        }


# ---------------------------------------------------------------------------
# Booking repository
# ---------------------------------------------------------------------------


class SqlBookingRepository:
    """
    ACID booking storage.

    add()        — inserts booking + outbox event in ONE transaction.
    set_status() — SELECT FOR UPDATE then UPDATE; atomic state-machine step.
    is_occupied()— SQL overlap query (replaces O(n) in-memory scan).
    """

    def __init__(self, session_factory: SessionMaker) -> None:
        self._sf = session_factory

    def add(
        self,
        booking_id: uuid.UUID,
        organization_id: uuid.UUID,
        customer_id: uuid.UUID,
        service_id: uuid.UUID,
        personnel_id: uuid.UUID,
        starts_at: datetime,
        ends_at: datetime,
        price_amount: Decimal,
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
            with self._sf() as s:
                with s.begin():
                    # Both rows committed atomically — the ACID guarantee.
                    s.add(row)
                    s.add(outbox)
                    s.flush()
                    return self._to_dict(row)
        except IntegrityError as exc:
            if isinstance(exc.orig, ExclusionViolation):
                raise HTTPException(409, "Time slot is no longer available")
            raise

    def get(self, booking_id: uuid.UUID) -> dict | None:
        with self._sf() as s:
            row = s.get(BookingRow, booking_id)
            if row is None:
                return None
            return self._to_dict(row)

    def list_all(self) -> list[dict]:
        with self._sf() as s:
            rows = s.execute(select(BookingRow)).scalars().all()
            return [self._to_dict(r) for r in rows]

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
        with self._sf() as s:
            with s.begin():
                row = s.get(BookingRow, booking_id, with_for_update=True)
                if row is None:
                    raise HTTPException(404, "Booking not found")
                if row.status not in allowed_from:
                    raise HTTPException(
                        409, f"Cannot change '{row.status}' to '{new_status}'"
                    )
                row.status = new_status
                if new_status == "completed":
                    row.completed_at = datetime.now(timezone.utc)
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
        with self._sf() as s:
            with s.begin():
                row = s.get(BookingRow, booking_id, with_for_update=True)
                if row is None:
                    raise HTTPException(404, "Booking not found")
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
        with self._sf() as s:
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
        }


# ---------------------------------------------------------------------------
# Notification repository
# ---------------------------------------------------------------------------


class SqlNotificationRepository:
    """Append-only log of booking lifecycle notifications."""

    def __init__(self, session_factory: SessionMaker) -> None:
        self._sf = session_factory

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
        with self._sf() as s:
            with s.begin():
                s.add(row)
                s.flush()
                return {
                    "id": row.id,
                    "booking_id": row.booking_id,
                    "kind": row.kind,
                    "created_at": row.created_at,
                }

    def list_all(self) -> list[dict]:
        with self._sf() as s:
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


# ---------------------------------------------------------------------------
# Calendar sync (Integrations) repository
# ---------------------------------------------------------------------------


class SqlCalendarSyncRepository:
    """Append-only log of external calendar sync actions."""

    def __init__(self, session_factory: SessionMaker) -> None:
        self._sf = session_factory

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
        with self._sf() as s:
            with s.begin():
                s.add(row)
                s.flush()
                return {
                    "id": row.id,
                    "booking_id": row.booking_id,
                    "action": row.action,
                    "synced_at": row.synced_at,
                }

    def list_all(self) -> list[dict]:
        with self._sf() as s:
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


# ---------------------------------------------------------------------------
# Audit repository
# ---------------------------------------------------------------------------


class SqlAuditRepository:
    """Immutable audit trail for all domain events."""

    def __init__(self, session_factory: SessionMaker) -> None:
        self._sf = session_factory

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
        with self._sf() as s:
            with s.begin():
                s.add(row)
                s.flush()
                return {
                    "id": row.id,
                    "event": row.event,
                    "data": row.data,
                    "occurred_at": row.occurred_at,
                }

    def list_all(self) -> list[dict]:
        with self._sf() as s:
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
