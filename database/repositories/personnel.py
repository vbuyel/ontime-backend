"""Personnel repository implementation."""
from __future__ import annotations

import uuid
from datetime import date, time

from sqlalchemy import and_, select

from database.models.personnel import (
    PersonnelRow,
    PersonnelServiceRow,
    WorkingHoursRow,
)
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

    def list_all(self) -> list[dict]:
        with self._session() as s:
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
        with self._session() as s:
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
