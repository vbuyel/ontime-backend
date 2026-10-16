"""Personnel repository implementation.

Working hours are stored per weekday in ``working_hours``; a new master gets Mon–Fri rows
with the supplied hours.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import UTC, date, datetime, time
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from database.models.booking import BookingRow
from database.models.catalog import ServiceRow
from database.models.features import SubscriptionRow
from database.models.personnel import (
    PersonnelRow,
    PersonnelServiceRow,
    ScheduleExceptionRow,
    WorkingHoursRow,
)
from database.models.user import InvitationRow, UserRow
from services.exceptions import ConflictError, PaymentRequiredError, ValidationError
from services.pagination import DEFAULT_LIMIT
from services.personnel.records import (
    PersonnelRecord,
    ScheduleExceptionRecord,
    WorkingHoursRecord,
)
from services.personnel.repository import AbstractPersonnelRepository

from .base import BaseSqlRepository, to_record
from .booking import _is_live, _overlaps
from .erasure import deactivate_users
from .paging import Keyset
from .personnel_profiles import PersonnelProfiles, make_record

_KEYSET = Keyset(PersonnelRow.created_at, PersonnelRow.id)
WEEKDAYS = range(5)  # Mon–Fri


class SqlPersonnelRepository(BaseSqlRepository, AbstractPersonnelRepository):
    # --- masters --------------------------------------------------------
    def add(
        self,
        personnel_id: uuid.UUID,
        organization_id: uuid.UUID,
        name: str,
        service_ids: set[uuid.UUID],
        work_start: time,
        work_end: time,
        email: str | None = None,
    ) -> PersonnelRecord:
        row = PersonnelRow(
            id=personnel_id, organization_id=organization_id, name=name, bio="", email=email
        )
        with self._transaction() as s:
            _enforce_plan_limit(s, organization_id)
            s.add(row)
            s.flush()
            s.add_all(_weekly_hours(personnel_id, work_start, work_end))
            _ensure_single_master(s, service_ids, personnel_id)
            _assign(s, organization_id, personnel_id, service_ids)
            return make_record(row, (work_start, work_end), list(service_ids))

    def get(self, item_id: uuid.UUID, include_deleted: bool = False) -> PersonnelRecord | None:
        with self._session() as s:
            row = s.get(PersonnelRow, item_id)
            if row is None or (row.deleted_at is not None and not include_deleted):
                return None
            return PersonnelProfiles(s).records([row])[0]

    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[PersonnelRecord], str | None]:
        """Live masters, keyset-paginated; hours and services are batch-loaded."""
        stmt = select(PersonnelRow).where(PersonnelRow.deleted_at.is_(None))
        if organization_id is not None:
            stmt = stmt.where(PersonnelRow.organization_id == organization_id)
        with self._session() as s:
            rows, next_cursor = _KEYSET.page(s, stmt, cursor, limit)
            return PersonnelProfiles(s).records(rows), next_cursor

    def eligible(self, service_id: uuid.UUID, day: date | None = None) -> list[PersonnelRecord]:
        """Live masters performing *service_id* (working on *day*, when given)."""
        with self._session() as s:
            ids = list(
                s.execute(
                    select(PersonnelServiceRow.personnel_id).where(
                        PersonnelServiceRow.service_id == service_id
                    )
                ).scalars()
            )
            profiles = PersonnelProfiles(s)
            hours = profiles.hours_on(ids, day) if day is not None else profiles.first_hours(ids)
            working = [pid for pid in ids if day is None or pid in hours]
            return profiles.records(_live_rows(s, working), hours)

    def update(self, personnel_id: uuid.UUID, changes: dict[str, Any]) -> PersonnelRecord | None:
        """Partial update of name / bio / email; ``None`` for an unknown or deleted master."""
        with self._transaction() as s:
            row = _live_locked(s, personnel_id)
            if row is None:
                return None
            for field in ("name", "bio", "email"):
                if field in changes:
                    setattr(row, field, changes[field])
        return self.get(personnel_id)

    def soft_delete(self, personnel_id: uuid.UUID) -> bool:
        """Retire a master. 409 while live future bookings exist (open question A.3).

        The linked staff account is disabled (and its e-mail freed), pending
        invitations are withdrawn. Past bookings and reviews stay untouched.
        """
        with self._transaction() as s:
            row = _live_locked(s, personnel_id)
            if row is None:
                return False
            _ensure_no_future_bookings(s, personnel_id, None)
            row.deleted_at = datetime.now(UTC)
            s.execute(
                delete(PersonnelServiceRow).where(PersonnelServiceRow.personnel_id == personnel_id)
            )
            s.execute(
                delete(InvitationRow).where(
                    InvitationRow.personnel_id == personnel_id, InvitationRow.accepted_at.is_(None)
                )
            )
            deactivate_users(s, UserRow.personnel_id == personnel_id)
            return True

    def has_active_bookings(
        self, personnel_id: uuid.UUID, starts_at: datetime, ends_at: datetime
    ) -> bool:
        """Is there a live (confirmed / unexpired held) booking overlapping the window?"""
        stmt = select(BookingRow.id).where(
            BookingRow.personnel_id == personnel_id, _is_live(), _overlaps(starts_at, ends_at)
        )
        with self._session() as s:
            return s.execute(stmt.limit(1)).scalar_one_or_none() is not None

    # --- assigned services ------------------------------------------------
    def replace_services(
        self, personnel_id: uuid.UUID, service_ids: set[uuid.UUID]
    ) -> PersonnelRecord | None:
        """Make *service_ids* the complete set of services the master performs.

        409 when a service that would be dropped still has live future bookings of
        this master (open question A.3: forbid instead of cancelling); 422 for a service
        that is not an active offering of the master's organization.
        """
        with self._transaction() as s:
            row = _live_locked(s, personnel_id)
            if row is None:
                return None
            current = _assigned(s, personnel_id)
            added, removed = service_ids - current, current - service_ids
            _check_offered(s, row, added)
            _unassign(s, personnel_id, removed)
            _assign(s, row.organization_id, personnel_id, added)
        return self.get(personnel_id)

    def remove_service(self, personnel_id: uuid.UUID, service_id: uuid.UUID) -> bool:
        """Stop assigning one service; ``False`` if it was not assigned."""
        with self._transaction() as s:
            row = _live_locked(s, personnel_id)
            if row is None:
                return False
            assigned = s.get(PersonnelServiceRow, (row.organization_id, personnel_id, service_id))
            if assigned is None:
                return False
            _ensure_no_future_bookings(s, personnel_id, {service_id})
            s.delete(assigned)
            return True

    # --- working hours -------------------------------------------------------
    def list_working_hours(self, personnel_id: uuid.UUID) -> list[WorkingHoursRecord]:
        stmt = (
            select(WorkingHoursRow)
            .where(WorkingHoursRow.personnel_id == personnel_id)
            .order_by(WorkingHoursRow.weekday)
        )
        with self._session() as s:
            return [to_record(WorkingHoursRecord, r) for r in s.execute(stmt).scalars()]

    def replace_working_hours(
        self, personnel_id: uuid.UUID, entries: list[tuple[int, time, time]]
    ) -> list[WorkingHoursRecord]:
        """Atomically replace the whole weekly schedule."""
        rows = [
            _hours_row(personnel_id, weekday, start, end) for weekday, start, end in sorted(entries)
        ]
        with self._transaction() as s:
            s.execute(delete(WorkingHoursRow).where(WorkingHoursRow.personnel_id == personnel_id))
            s.add_all(rows)
            s.flush()
            return [to_record(WorkingHoursRecord, r) for r in rows]

    def delete_working_hours(self, personnel_id: uuid.UUID, hour_id: uuid.UUID) -> bool:
        stmt = delete(WorkingHoursRow).where(
            WorkingHoursRow.id == hour_id, WorkingHoursRow.personnel_id == personnel_id
        )
        with self._transaction() as s:
            return s.execute(stmt.returning(WorkingHoursRow.id)).first() is not None

    # --- schedule exceptions ------------------------------------------------
    def add_schedule_exception(
        self,
        personnel_id: uuid.UUID,
        day: date,
        unavailable: bool,
        work_start: time | None,
        work_end: time | None,
    ) -> ScheduleExceptionRecord | None:
        """Upsert the exception of *day*; returns ``None`` for an unknown personnel."""
        with self._transaction() as s:
            if s.get(PersonnelRow, personnel_id) is None:
                return None
            row = _exception_row(s, personnel_id, day)
            row.unavailable = unavailable
            row.work_start = work_start
            row.work_end = work_end
            s.flush()
            return to_record(ScheduleExceptionRecord, row)

    def list_schedule_exceptions(
        self,
        personnel_id: uuid.UUID,
        from_day: date | None = None,
        to_day: date | None = None,
    ) -> list[ScheduleExceptionRecord]:
        stmt = select(ScheduleExceptionRow).where(ScheduleExceptionRow.personnel_id == personnel_id)
        if from_day is not None:
            stmt = stmt.where(ScheduleExceptionRow.day >= from_day)
        if to_day is not None:
            stmt = stmt.where(ScheduleExceptionRow.day <= to_day)
        with self._session() as s:
            rows = s.execute(stmt.order_by(ScheduleExceptionRow.day)).scalars()
            return [to_record(ScheduleExceptionRecord, r) for r in rows]

    def delete_schedule_exception(self, personnel_id: uuid.UUID, exception_id: uuid.UUID) -> bool:
        stmt = delete(ScheduleExceptionRow).where(
            ScheduleExceptionRow.id == exception_id,
            ScheduleExceptionRow.personnel_id == personnel_id,
        )
        with self._transaction() as s:
            return s.execute(stmt.returning(ScheduleExceptionRow.id)).first() is not None


# --- helpers (run inside the caller's session / transaction) -------------------
def _live_locked(s: Session, personnel_id: uuid.UUID) -> PersonnelRow | None:
    row = s.get(PersonnelRow, personnel_id, with_for_update=True)
    return None if row is None or row.deleted_at is not None else row


def _live_rows(s: Session, ids: list[uuid.UUID]) -> list[PersonnelRow]:
    """Live rows of *ids*, in the order of *ids*."""
    rows = s.execute(
        select(PersonnelRow).where(PersonnelRow.id.in_(ids), PersonnelRow.deleted_at.is_(None))
    ).scalars()
    by_id = {row.id: row for row in rows}
    return [by_id[pid] for pid in ids if pid in by_id]


def _enforce_plan_limit(s: Session, organization_id: uuid.UUID) -> None:
    """Block new masters while the subscription is overdue.

    The plan's cap on masters is checked by ``SubscriptionPlanLimits``. The subscription
    row is locked so the overdue check and the insert cannot race a status change.
    """
    from core.config import settings

    if settings.is_development_mode:
        return
    sub = s.execute(
        select(SubscriptionRow)
        .where(SubscriptionRow.organization_id == organization_id)
        .with_for_update()
    ).scalar_one_or_none()
    if sub is not None and sub.status in ("past_due", "unpaid", "canceled"):
        raise PaymentRequiredError("The subscription is overdue; adding masters is blocked")


def _ensure_single_master(s: Session, service_ids: set[uuid.UUID], personnel_id: uuid.UUID) -> None:
    """A catalogue service belongs to exactly one master."""
    if not service_ids:
        return
    taken = s.execute(
        select(PersonnelServiceRow.service_id).where(
            PersonnelServiceRow.service_id.in_(service_ids),
            PersonnelServiceRow.personnel_id != personnel_id,
        )
    ).first()
    if taken is not None:
        raise ConflictError("A service belongs to exactly one master")


def _assigned(s: Session, personnel_id: uuid.UUID) -> set[uuid.UUID]:
    stmt = select(PersonnelServiceRow.service_id).where(
        PersonnelServiceRow.personnel_id == personnel_id
    )
    return set(s.execute(stmt).scalars())


def _check_offered(s: Session, row: PersonnelRow, added: set[uuid.UUID]) -> None:
    """New services must be live offerings of the master's organization, free of masters."""
    if not added:
        return
    known = set(
        s.execute(
            select(ServiceRow.id).where(
                ServiceRow.id.in_(added),
                ServiceRow.organization_id == row.organization_id,
                ServiceRow.deleted_at.is_(None),
            )
        ).scalars()
    )
    if known != added:
        raise ValidationError("Unknown service for this organization")
    _ensure_single_master(s, added, row.id)


def _assign(
    s: Session,
    organization_id: uuid.UUID,
    personnel_id: uuid.UUID,
    service_ids: Iterable[uuid.UUID],
) -> None:
    s.add_all(
        PersonnelServiceRow(
            organization_id=organization_id, personnel_id=personnel_id, service_id=service_id
        )
        for service_id in service_ids
    )


def _unassign(s: Session, personnel_id: uuid.UUID, service_ids: set[uuid.UUID]) -> None:
    if not service_ids:
        return
    _ensure_no_future_bookings(s, personnel_id, service_ids)
    s.execute(
        delete(PersonnelServiceRow).where(
            PersonnelServiceRow.personnel_id == personnel_id,
            PersonnelServiceRow.service_id.in_(service_ids),
        )
    )


def _ensure_no_future_bookings(
    s: Session, personnel_id: uuid.UUID, service_ids: set[uuid.UUID] | None
) -> None:
    stmt = select(BookingRow.id).where(
        BookingRow.personnel_id == personnel_id, _is_live(), BookingRow.ends_at > func.now()
    )
    if service_ids is not None:
        stmt = stmt.where(BookingRow.service_id.in_(service_ids))
    blocking = list(s.execute(stmt.order_by(BookingRow.starts_at).limit(20)).scalars())
    if blocking:
        raise ConflictError(
            "Active bookings exist; reschedule or cancel them first: "
            + ", ".join(str(b) for b in blocking)
        )


def _hours_row(personnel_id: uuid.UUID, weekday: int, start: time, end: time) -> WorkingHoursRow:
    return WorkingHoursRow(
        id=uuid.uuid4(), personnel_id=personnel_id, weekday=weekday, work_start=start, work_end=end
    )


def _weekly_hours(personnel_id: uuid.UUID, start: time, end: time) -> list[WorkingHoursRow]:
    return [_hours_row(personnel_id, weekday, start, end) for weekday in WEEKDAYS]


def _exception_row(s: Session, personnel_id: uuid.UUID, day: date) -> ScheduleExceptionRow:
    row = s.execute(
        select(ScheduleExceptionRow).where(
            ScheduleExceptionRow.personnel_id == personnel_id, ScheduleExceptionRow.day == day
        )
    ).scalar_one_or_none()
    if row is None:
        row = ScheduleExceptionRow(id=uuid.uuid4(), personnel_id=personnel_id, day=day)
        s.add(row)
    return row
