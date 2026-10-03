"""Personnel repository implementation."""
from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, time

from sqlalchemy import and_, or_, select

from database.models.personnel import (
    PersonnelRow,
    PersonnelServiceRow,
    WorkingHoursRow,
)
from services.pagination import DEFAULT_LIMIT, clamp_limit, decode_cursor, encode_cursor

from .base import BaseSqlRepository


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
        with self._session() as s:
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
        stmt = select(PersonnelRow)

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
                    select(PersonnelRow).where(PersonnelRow.id.in_(personnel_ids))
                ).scalars().all()
            )
            personnel_map = {r.id: r for r in p_rows}

            # 3. Batch fetch working hours
            hours_by_pid: dict[uuid.UUID, WorkingHoursRow] = {}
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
                hours_by_pid = {h.personnel_id: h for h in hours_rows}
                # Filter down to personnel available on this weekday
                active_pids = [pid for pid in personnel_ids if pid in hours_by_pid]
            else:
                hours_rows = s.execute(
                    select(WorkingHoursRow)
                    .where(WorkingHoursRow.personnel_id.in_(personnel_ids))
                    .order_by(WorkingHoursRow.weekday.asc())
                ).scalars().all()
                for h in hours_rows:
                    if h.personnel_id not in hours_by_pid:
                        hours_by_pid[h.personnel_id] = h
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
                hours = hours_by_pid.get(pid)
                work_start = hours.work_start if hours else time(9, 0)
                work_end = hours.work_end if hours else time(17, 0)
                sids = services_by_pid.get(pid, [])
                result.append(self._make_dict(row, work_start, work_end, sids))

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
            "created_at": row.created_at,
        }
