"""Values returned by the personnel repository."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, time

from services.shared.base_record import BaseRecord


@dataclass(frozen=True, kw_only=True)
class PersonnelRecord(BaseRecord):
    id: uuid.UUID
    organization_id: uuid.UUID
    name: str
    bio: str
    email: str | None
    rating_avg: float
    rating_count: int
    service_ids: set[str]
    work_start: time
    work_end: time
    created_at: datetime


@dataclass(frozen=True, kw_only=True)
class WorkingHoursRecord(BaseRecord):
    id: uuid.UUID
    weekday: int
    work_start: time
    work_end: time


@dataclass(frozen=True, kw_only=True)
class ScheduleExceptionRecord(BaseRecord):
    id: uuid.UUID
    personnel_id: uuid.UUID
    day: date
    unavailable: bool
    work_start: time | None
    work_end: time | None
