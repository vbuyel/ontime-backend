"""Personnel storage contract (abstract repository)."""
from __future__ import annotations

import uuid
from abc import abstractmethod
from datetime import date, datetime, time
from typing import Any

from services.pagination import DEFAULT_LIMIT
from services.personnel.records import PersonnelRecord, ScheduleExceptionRecord, WorkingHoursRecord
from services.shared.base_repository import BaseRepository


class AbstractPersonnelRepository(BaseRepository):
    """Personnel storage.

    Implemented by ``database.repositories.personnel.SqlPersonnelRepository``.
    """

    @abstractmethod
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
        ...

    @abstractmethod
    def get(self, item_id: uuid.UUID, include_deleted: bool = False) -> PersonnelRecord | None:
        ...

    @abstractmethod
    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[PersonnelRecord], str | None]:
        """Live masters, keyset-paginated; hours and services are batch-loaded."""

    @abstractmethod
    def eligible(self, service_id: uuid.UUID, day: date | None = None) -> list[PersonnelRecord]:
        """Live masters performing *service_id* (working on *day*, when given)."""

    @abstractmethod
    def update(self, personnel_id: uuid.UUID, changes: dict[str, Any]) -> PersonnelRecord | None:
        """Partial update of name / bio / email; ``None`` for an unknown or deleted master."""

    @abstractmethod
    def soft_delete(self, personnel_id: uuid.UUID) -> bool:
        """Retire a master. 409 while live future bookings exist (open question A.3)."""

    @abstractmethod
    def has_active_bookings(
        self, personnel_id: uuid.UUID, starts_at: datetime, ends_at: datetime
    ) -> bool:
        """Is there a live (confirmed / unexpired held) booking overlapping the window?"""

    @abstractmethod
    def replace_services(
        self, personnel_id: uuid.UUID, service_ids: set[uuid.UUID]
    ) -> PersonnelRecord | None:
        """Make *service_ids* the complete set of services the master performs."""

    @abstractmethod
    def remove_service(self, personnel_id: uuid.UUID, service_id: uuid.UUID) -> bool:
        """Stop assigning one service; ``False`` if it was not assigned."""

    @abstractmethod
    def list_working_hours(self, personnel_id: uuid.UUID) -> list[WorkingHoursRecord]:
        ...

    @abstractmethod
    def replace_working_hours(
        self, personnel_id: uuid.UUID, entries: list[tuple[int, time, time]]
    ) -> list[WorkingHoursRecord]:
        """Atomically replace the whole weekly schedule."""

    @abstractmethod
    def delete_working_hours(self, personnel_id: uuid.UUID, hour_id: uuid.UUID) -> bool:
        ...

    @abstractmethod
    def add_schedule_exception(
        self,
        personnel_id: uuid.UUID,
        day: date,
        unavailable: bool,
        work_start: time | None,
        work_end: time | None,
    ) -> ScheduleExceptionRecord | None:
        """Upsert the exception of *day*; returns ``None`` for an unknown personnel."""

    @abstractmethod
    def list_schedule_exceptions(
        self,
        personnel_id: uuid.UUID,
        from_day: date | None = None,
        to_day: date | None = None,
    ) -> list[ScheduleExceptionRecord]:
        ...

    @abstractmethod
    def delete_schedule_exception(self, personnel_id: uuid.UUID, exception_id: uuid.UUID) -> bool:
        ...
