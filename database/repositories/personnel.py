"""Personnel repository implementation."""
from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, time
from typing import Any

from sqlalchemy import and_, delete, func, or_, select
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
from services.pagination import DEFAULT_LIMIT, clamp_limit, decode_cursor, encode_cursor

from .base import BaseSqlRepository
from .erasure import deactivate_users


class SqlPersonnelRepository(BaseSqlRepository):
    """
    Storage for staff/resource records.

    Working hours are stored per-weekday in `working_hours`.
    When creating a personnel member, Mon–Fri rows are inserted automatically
    using the supplied work_start / work_end times.
    """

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
        with self._transaction() as s:
            self._enforce_plan_limit(s, organization_id)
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

            # A catalogue service belongs to exactly one master.
            self._ensure_single_master(s, service_ids, personnel_id)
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

    @staticmethod
    def _enforce_plan_limit(s: Session, organization_id: uuid.UUID) -> None:
        """Block new masters while the subscription is overdue.

        There is no seat cap: each live master adds ``org_personnel_amount`` to the
        monthly bill. The subscription row is locked so the overdue check and the
        insert cannot race a status change.
        """
        sub = s.execute(
            select(SubscriptionRow)
            .where(SubscriptionRow.organization_id == organization_id)
            .with_for_update()
        ).scalar_one_or_none()
        if sub is None:
            return
        if sub.status in ("past_due", "unpaid", "canceled"):
            raise PaymentRequiredError("The subscription is overdue; adding masters is blocked")

    @staticmethod
    def _ensure_single_master(
        s: Session, service_ids: set[uuid.UUID], personnel_id: uuid.UUID
    ) -> None:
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

    def get(self, item_id: uuid.UUID, include_deleted: bool = False) -> dict | None:
        with self._session() as s:
            row = s.get(PersonnelRow, item_id)
            if row is None or (row.deleted_at is not None and not include_deleted):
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

    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]:
        """
        List personnel with multi-tenant scoping and keyset pagination.
        Fixes N+1: retrieves all working hours and assigned services in batch queries.
        """
        limit_val = clamp_limit(limit)
        stmt = select(PersonnelRow).where(PersonnelRow.deleted_at.is_(None))

        if organization_id is not None:
            stmt = stmt.where(PersonnelRow.organization_id == organization_id)

        if cursor:
            cursor_ts, cursor_id = decode_cursor(cursor)
            stmt = stmt.where(
                or_(
                    PersonnelRow.created_at > cursor_ts,
                    and_(
                        PersonnelRow.created_at == cursor_ts,
                        PersonnelRow.id > cursor_id,
                    ),
                )
            )

        stmt = stmt.order_by(
            PersonnelRow.created_at.asc(), PersonnelRow.id.asc()
        ).limit(limit_val + 1)

        with self._session() as s:
            rows = list(s.execute(stmt).scalars().all())

            next_cursor = None
            if len(rows) > limit_val:
                items = rows[:limit_val]
                next_cursor = encode_cursor(items[-1].created_at, items[-1].id)
            else:
                items = rows

            if not items:
                return [], None

            pids = [r.id for r in items]

            # Batch fetch working hours for all returned personnel (earliest weekday first)
            hours_rows = s.execute(
                select(WorkingHoursRow)
                .where(WorkingHoursRow.personnel_id.in_(pids))
                .order_by(WorkingHoursRow.weekday.asc())
            ).scalars().all()

            hours_by_pid: dict[uuid.UUID, WorkingHoursRow] = {}
            for h in hours_rows:
                if h.personnel_id not in hours_by_pid:
                    hours_by_pid[h.personnel_id] = h

            # Batch fetch all service assignments
            ps_rows = s.execute(
                select(PersonnelServiceRow).where(
                    PersonnelServiceRow.personnel_id.in_(pids)
                )
            ).scalars().all()

            services_by_pid: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
            for ps in ps_rows:
                services_by_pid[ps.personnel_id].append(ps.service_id)

            result = []
            for row in items:
                hours = hours_by_pid.get(row.id)
                work_start = hours.work_start if hours else time(9, 0)
                work_end = hours.work_end if hours else time(17, 0)
                sids = services_by_pid.get(row.id, [])
                result.append(self._make_dict(row, work_start, work_end, sids))

            return result, next_cursor

    def eligible(self, service_id: uuid.UUID, day: date | None = None) -> list[dict]:
        """
        Return personnel eligible for the given service.
        Fixes N+1: batch-fetches personnel, hours, and service IDs.
        """
        with self._session() as s:
            # 1. Fetch all personnel IDs assigned to this service
            personnel_ids = list(
                s.execute(
                    select(PersonnelServiceRow.personnel_id).where(
                        PersonnelServiceRow.service_id == service_id
                    )
                ).scalars().all()
            )

            if not personnel_ids:
                return []

            # 2. Batch fetch personnel rows
            p_rows = list(
                s.execute(
                    select(PersonnelRow).where(
                        PersonnelRow.id.in_(personnel_ids), PersonnelRow.deleted_at.is_(None)
                    )
                ).scalars().all()
            )
            personnel_map = {r.id: r for r in p_rows}

            # 3. Batch fetch working hours (+ schedule exceptions for *day*)
            hours_by_pid: dict[uuid.UUID, tuple[time, time]] = {}
            if day is not None:
                weekday = day.weekday()
                hours_rows = s.execute(
                    select(WorkingHoursRow).where(
                        and_(
                            WorkingHoursRow.personnel_id.in_(personnel_ids),
                            WorkingHoursRow.weekday == weekday,
                        )
                    )
                ).scalars().all()
                hours_by_pid = {h.personnel_id: (h.work_start, h.work_end) for h in hours_rows}

                # One query for every exception on that day: it overrides the weekly
                # schedule (day off, or alternate hours even on a normally free weekday).
                exceptions = s.execute(
                    select(ScheduleExceptionRow).where(
                        ScheduleExceptionRow.personnel_id.in_(personnel_ids),
                        ScheduleExceptionRow.day == day,
                    )
                ).scalars().all()
                for exc in exceptions:
                    if exc.unavailable or exc.work_start is None or exc.work_end is None:
                        hours_by_pid.pop(exc.personnel_id, None)
                    else:
                        hours_by_pid[exc.personnel_id] = (exc.work_start, exc.work_end)

                # Filter down to personnel working on this day
                active_pids = [pid for pid in personnel_ids if pid in hours_by_pid]
            else:
                hours_rows = s.execute(
                    select(WorkingHoursRow)
                    .where(WorkingHoursRow.personnel_id.in_(personnel_ids))
                    .order_by(WorkingHoursRow.weekday.asc())
                ).scalars().all()
                for h in hours_rows:
                    if h.personnel_id not in hours_by_pid:
                        hours_by_pid[h.personnel_id] = (h.work_start, h.work_end)
                active_pids = personnel_ids

            if not active_pids:
                return []

            # 4. Batch fetch all assigned service IDs for active personnel
            all_ps = s.execute(
                select(PersonnelServiceRow).where(
                    PersonnelServiceRow.personnel_id.in_(active_pids)
                )
            ).scalars().all()

            services_by_pid: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
            for ps in all_ps:
                services_by_pid[ps.personnel_id].append(ps.service_id)

            # 5. Assemble results in memory without further queries
            result = []
            for pid in active_pids:
                row = personnel_map.get(pid)
                if row is None:
                    continue
                work_start, work_end = hours_by_pid.get(pid, (time(9, 0), time(17, 0)))
                sids = services_by_pid.get(pid, [])
                result.append(self._make_dict(row, work_start, work_end, sids))

            return result

    # ------------------------------------------------------------------
    # Working hours
    # ------------------------------------------------------------------

    def list_working_hours(self, personnel_id: uuid.UUID) -> list[dict]:
        with self._session() as s:
            rows = s.execute(
                select(WorkingHoursRow)
                .where(WorkingHoursRow.personnel_id == personnel_id)
                .order_by(WorkingHoursRow.weekday)
            ).scalars().all()
            return [self._hours_dict(r) for r in rows]

    def replace_working_hours(
        self, personnel_id: uuid.UUID, entries: list[tuple[int, time, time]]
    ) -> list[dict]:
        """Atomically replace the whole weekly schedule."""
        with self._transaction() as s:
            s.execute(
                delete(WorkingHoursRow).where(WorkingHoursRow.personnel_id == personnel_id)
            )
            rows = [
                WorkingHoursRow(
                    id=uuid.uuid4(),
                    personnel_id=personnel_id,
                    weekday=weekday,
                    work_start=start,
                    work_end=end,
                )
                for weekday, start, end in sorted(entries)
            ]
            s.add_all(rows)
            s.flush()
            return [self._hours_dict(r) for r in rows]

    def delete_working_hours(self, personnel_id: uuid.UUID, hour_id: uuid.UUID) -> bool:
        with self._transaction() as s:
            deleted = s.execute(
                delete(WorkingHoursRow)
                .where(
                    WorkingHoursRow.id == hour_id,
                    WorkingHoursRow.personnel_id == personnel_id,
                )
                .returning(WorkingHoursRow.id)
            ).first()
            return deleted is not None

    # ------------------------------------------------------------------
    # Schedule exceptions
    # ------------------------------------------------------------------

    def add_schedule_exception(
        self,
        personnel_id: uuid.UUID,
        day: date,
        unavailable: bool,
        work_start: time | None,
        work_end: time | None,
    ) -> dict | None:
        """Upsert the exception of *day*; returns ``None`` for an unknown personnel."""
        with self._transaction() as s:
            if s.get(PersonnelRow, personnel_id) is None:
                return None
            row = s.execute(
                select(ScheduleExceptionRow).where(
                    ScheduleExceptionRow.personnel_id == personnel_id,
                    ScheduleExceptionRow.day == day,
                )
            ).scalar_one_or_none()
            if row is None:
                row = ScheduleExceptionRow(id=uuid.uuid4(), personnel_id=personnel_id, day=day)
                s.add(row)
            row.unavailable = unavailable
            row.work_start = work_start
            row.work_end = work_end
            s.flush()
            return self._exception_dict(row)

    def list_schedule_exceptions(
        self,
        personnel_id: uuid.UUID,
        from_day: date | None = None,
        to_day: date | None = None,
    ) -> list[dict]:
        stmt = select(ScheduleExceptionRow).where(
            ScheduleExceptionRow.personnel_id == personnel_id
        )
        if from_day is not None:
            stmt = stmt.where(ScheduleExceptionRow.day >= from_day)
        if to_day is not None:
            stmt = stmt.where(ScheduleExceptionRow.day <= to_day)
        with self._session() as s:
            rows = s.execute(stmt.order_by(ScheduleExceptionRow.day)).scalars().all()
            return [self._exception_dict(r) for r in rows]

    def delete_schedule_exception(self, personnel_id: uuid.UUID, exception_id: uuid.UUID) -> bool:
        with self._transaction() as s:
            deleted = s.execute(
                delete(ScheduleExceptionRow)
                .where(
                    ScheduleExceptionRow.id == exception_id,
                    ScheduleExceptionRow.personnel_id == personnel_id,
                )
                .returning(ScheduleExceptionRow.id)
            ).first()
            return deleted is not None

    def has_active_bookings(
        self, personnel_id: uuid.UUID, starts_at: datetime, ends_at: datetime
    ) -> bool:
        """Is there a live (confirmed / unexpired held) booking overlapping the window?"""
        with self._session() as s:
            found = s.execute(
                select(BookingRow.id)
                .where(
                    BookingRow.personnel_id == personnel_id,
                    or_(
                        BookingRow.status == "confirmed",
                        and_(BookingRow.status == "held", BookingRow.held_until >= func.now()),
                    ),
                    BookingRow.starts_at < ends_at,
                    BookingRow.ends_at > starts_at,
                )
                .limit(1)
            ).scalar_one_or_none()
            return found is not None

    # ------------------------------------------------------------------
    # Profile, assigned services, deletion (phase 4)
    # ------------------------------------------------------------------
    def update(self, personnel_id: uuid.UUID, changes: dict[str, Any]) -> dict | None:
        """Partial update of name / bio; ``None`` for an unknown or deleted master."""
        with self._transaction() as s:
            row = s.get(PersonnelRow, personnel_id, with_for_update=True)
            if row is None or row.deleted_at is not None:
                return None
            for field in ("name", "bio"):
                if field in changes:
                    setattr(row, field, changes[field])
            s.flush()
        return self.get(personnel_id)

    def replace_services(
        self, personnel_id: uuid.UUID, service_ids: set[uuid.UUID]
    ) -> dict | None:
        """Make *service_ids* the complete set of services the master performs.

        409 when a service that would be dropped still has live future bookings of
        this master (open question A.3: forbid instead of cancelling); 422 for a service
        that is not an active offering of the master's organization.
        """
        with self._transaction() as s:
            row = s.get(PersonnelRow, personnel_id, with_for_update=True)
            if row is None or row.deleted_at is not None:
                return None
            current = set(
                s.execute(
                    select(PersonnelServiceRow.service_id).where(
                        PersonnelServiceRow.personnel_id == personnel_id
                    )
                ).scalars()
            )
            added = service_ids - current
            if added:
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
                self._ensure_single_master(s, added, personnel_id)
            removed = current - service_ids
            if removed:
                self._ensure_no_future_bookings(s, personnel_id, removed)
                s.execute(
                    delete(PersonnelServiceRow).where(
                        PersonnelServiceRow.personnel_id == personnel_id,
                        PersonnelServiceRow.service_id.in_(removed),
                    )
                )
            for service_id in added:
                s.add(
                    PersonnelServiceRow(
                        organization_id=row.organization_id,
                        personnel_id=personnel_id,
                        service_id=service_id,
                    )
                )
        return self.get(personnel_id)

    def remove_service(self, personnel_id: uuid.UUID, service_id: uuid.UUID) -> bool:
        """Stop assigning one service; ``False`` if it was not assigned."""
        with self._transaction() as s:
            row = s.get(PersonnelRow, personnel_id, with_for_update=True)
            if row is None or row.deleted_at is not None:
                return False
            assigned = s.get(PersonnelServiceRow, (row.organization_id, personnel_id, service_id))
            if assigned is None:
                return False
            self._ensure_no_future_bookings(s, personnel_id, {service_id})
            s.delete(assigned)
            return True

    def soft_delete(self, personnel_id: uuid.UUID) -> bool:
        """Retire a master. 409 while live future bookings exist (open question A.3).

        The linked staff account is disabled (and its e-mail freed), pending
        invitations are withdrawn. Past bookings and reviews stay untouched.
        """
        with self._transaction() as s:
            row = s.get(PersonnelRow, personnel_id, with_for_update=True)
            if row is None or row.deleted_at is not None:
                return False
            self._ensure_no_future_bookings(s, personnel_id, None)
            row.deleted_at = datetime.now(UTC)
            s.execute(
                delete(PersonnelServiceRow).where(PersonnelServiceRow.personnel_id == personnel_id)
            )
            s.execute(
                delete(InvitationRow).where(
                    InvitationRow.personnel_id == personnel_id,
                    InvitationRow.accepted_at.is_(None),
                )
            )
            deactivate_users(s, UserRow.personnel_id == personnel_id)
            return True

    @staticmethod
    def _ensure_no_future_bookings(
        s: Any, personnel_id: uuid.UUID, service_ids: set[uuid.UUID] | None
    ) -> None:
        stmt = select(BookingRow.id).where(
            BookingRow.personnel_id == personnel_id,
            or_(
                BookingRow.status == "confirmed",
                and_(BookingRow.status == "held", BookingRow.held_until >= func.now()),
            ),
            BookingRow.ends_at > func.now(),
        )
        if service_ids is not None:
            stmt = stmt.where(BookingRow.service_id.in_(service_ids))
        blocking = list(s.execute(stmt.order_by(BookingRow.starts_at).limit(20)).scalars())
        if blocking:
            raise ConflictError(
                "Active bookings exist; reschedule or cancel them first: "
                + ", ".join(str(b) for b in blocking)
            )

    @staticmethod
    def _hours_dict(r: WorkingHoursRow) -> dict:
        return {
            "id": r.id,
            "weekday": r.weekday,
            "work_start": r.work_start,
            "work_end": r.work_end,
        }

    @staticmethod
    def _exception_dict(r: ScheduleExceptionRow) -> dict:
        return {
            "id": r.id,
            "personnel_id": r.personnel_id,
            "day": r.day,
            "unavailable": r.unavailable,
            "work_start": r.work_start,
            "work_end": r.work_end,
        }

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
            "bio": row.bio,
            "rating_avg": float(row.rating_avg or 0),
            "rating_count": row.rating_count or 0,
            "service_ids": {str(sid) for sid in service_ids},
            "work_start": work_start,
            "work_end": work_end,
            "created_at": row.created_at,
        }
