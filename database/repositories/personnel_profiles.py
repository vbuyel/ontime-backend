"""Batch loading of masters' default hours and services (no N+1 queries)."""
from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import date, time

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models.personnel import (
    PersonnelRow,
    PersonnelServiceRow,
    ScheduleExceptionRow,
    WorkingHoursRow,
)
from services.personnel.records import PersonnelRecord

from .base import to_record

Hours = tuple[time, time]
DEFAULT_HOURS: Hours = (time(9, 0), time(17, 0))


class PersonnelProfiles:
    """Turns ``PersonnelRow``s into records with one query per related table."""

    def __init__(self, session: Session) -> None:
        self._s = session

    def records(
        self, rows: Sequence[PersonnelRow], hours: dict[uuid.UUID, Hours] | None = None
    ) -> list[PersonnelRecord]:
        """*hours* defaults to each master's earliest weekday schedule."""
        ids = [row.id for row in rows]
        hours = self.first_hours(ids) if hours is None else hours
        services = self.service_ids(ids)
        return [
            make_record(row, hours.get(row.id, DEFAULT_HOURS), services.get(row.id, []))
            for row in rows
        ]

    def first_hours(self, ids: list[uuid.UUID]) -> dict[uuid.UUID, Hours]:
        rows = self._s.execute(
            select(WorkingHoursRow)
            .where(WorkingHoursRow.personnel_id.in_(ids))
            .order_by(WorkingHoursRow.weekday.asc())
        ).scalars()
        hours: dict[uuid.UUID, Hours] = {}
        for row in rows:
            hours.setdefault(row.personnel_id, (row.work_start, row.work_end))
        return hours

    def hours_on(self, ids: list[uuid.UUID], day: date) -> dict[uuid.UUID, Hours]:
        """Who works on *day* and when: the weekly schedule, then that day's exceptions
        (a day off, or alternate hours even on a normally free weekday)."""
        weekly = self._s.execute(
            select(WorkingHoursRow).where(
                WorkingHoursRow.personnel_id.in_(ids), WorkingHoursRow.weekday == day.weekday()
            )
        ).scalars()
        hours = {row.personnel_id: (row.work_start, row.work_end) for row in weekly}
        exceptions = self._s.execute(
            select(ScheduleExceptionRow).where(
                ScheduleExceptionRow.personnel_id.in_(ids), ScheduleExceptionRow.day == day
            )
        ).scalars()
        for exc in exceptions:
            if exc.unavailable or exc.work_start is None or exc.work_end is None:
                hours.pop(exc.personnel_id, None)
            else:
                hours[exc.personnel_id] = (exc.work_start, exc.work_end)
        return hours

    def service_ids(self, ids: list[uuid.UUID]) -> dict[uuid.UUID, list[uuid.UUID]]:
        rows = self._s.execute(
            select(PersonnelServiceRow).where(PersonnelServiceRow.personnel_id.in_(ids))
        ).scalars()
        services: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
        for row in rows:
            services[row.personnel_id].append(row.service_id)
        return services


def make_record(row: PersonnelRow, hours: Hours, service_ids: list[uuid.UUID]) -> PersonnelRecord:
    return to_record(
        PersonnelRecord,
        row,
        rating_avg=float(row.rating_avg or 0),
        rating_count=row.rating_count or 0,
        service_ids={str(sid) for sid in service_ids},
        work_start=hours[0],
        work_end=hours[1],
    )
