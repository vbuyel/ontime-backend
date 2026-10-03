"""Personnel storage protocol (ISP / DIP)."""
from __future__ import annotations

import uuid
from datetime import date, datetime, time
from typing import Any, Protocol

from services.pagination import DEFAULT_LIMIT


class PersonnelStore(Protocol):
    def add(
        self,
        personnel_id: uuid.UUID,
        organization_id: uuid.UUID,
        name: str,
        service_ids: set[uuid.UUID],
        work_start: time,
        work_end: time,
    ) -> dict: ...
    def get(self, item_id: uuid.UUID, include_deleted: bool = False) -> dict | None: ...
    def update(self, personnel_id: uuid.UUID, changes: dict[str, Any]) -> dict | None: ...
    def replace_services(
        self, personnel_id: uuid.UUID, service_ids: set[uuid.UUID]
    ) -> dict | None: ...
    def remove_service(self, personnel_id: uuid.UUID, service_id: uuid.UUID) -> bool: ...
    def soft_delete(self, personnel_id: uuid.UUID) -> bool: ...
    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]: ...
    def eligible(
        self, service_id: uuid.UUID, day: date | None = None
    ) -> list[dict]: ...
    def list_working_hours(self, personnel_id: uuid.UUID) -> list[dict]: ...
    def replace_working_hours(
        self, personnel_id: uuid.UUID, entries: list[tuple[int, time, time]]
    ) -> list[dict]: ...
    def delete_working_hours(self, personnel_id: uuid.UUID, hour_id: uuid.UUID) -> bool: ...
    def add_schedule_exception(
        self,
        personnel_id: uuid.UUID,
        day: date,
        unavailable: bool,
        work_start: time | None,
        work_end: time | None,
    ) -> dict | None: ...
    def list_schedule_exceptions(
        self,
        personnel_id: uuid.UUID,
        from_day: date | None = None,
        to_day: date | None = None,
    ) -> list[dict]: ...
    def delete_schedule_exception(
        self, personnel_id: uuid.UUID, exception_id: uuid.UUID
    ) -> bool: ...
    def has_active_bookings(
        self, personnel_id: uuid.UUID, starts_at: datetime, ends_at: datetime
    ) -> bool: ...
