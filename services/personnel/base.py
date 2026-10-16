"""Personnel service contract (abstract base class)."""
from __future__ import annotations

from abc import abstractmethod
from datetime import date
from typing import Any

from services.pagination import DEFAULT_LIMIT, Page
from services.personnel.models import (
    Personnel,
    PersonnelCreate,
    ScheduleException,
    ScheduleExceptionCreate,
    WorkingHours,
    WorkingHoursReplace,
)
from services.shared.base_service import BaseService


class AbstractPersonnelService(BaseService):
    """Personnel use cases. Implemented by ``services.personnel.service.PersonnelService``."""

    @abstractmethod
    def create(self, data: PersonnelCreate) -> Personnel:
        ...

    @abstractmethod
    def get(self, item_id: str, *, include_deleted: bool = False) -> Personnel:
        """A live master; retired ones are 404 unless ``include_deleted`` (e-mail context)."""

    @abstractmethod
    def update(self, item_id: str, changes: dict[str, Any]) -> Personnel:
        ...

    @abstractmethod
    def replace_services(self, item_id: str, service_ids: set[str]) -> Personnel:
        """Replace the master's services; 409 if a removed one has live future bookings."""

    @abstractmethod
    def remove_service(self, item_id: str, service_id: str) -> None:
        ...

    @abstractmethod
    def delete(self, item_id: str) -> None:
        """Retire a master; 409 while live future bookings exist (open question A.3)."""

    @abstractmethod
    def list_all(
        self,
        organization_id: str | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> Page[Personnel]:
        ...

    @abstractmethod
    def eligible(self, service_id: str, day: date | None = None) -> list[Personnel]:
        """Return personnel eligible for *service_id*, optionally filtered by *day*."""

    @abstractmethod
    def list_working_hours(self, personnel_id: str) -> list[WorkingHours]:
        ...

    @abstractmethod
    def replace_working_hours(
        self, personnel_id: str, data: WorkingHoursReplace
    ) -> list[WorkingHours]:
        ...

    @abstractmethod
    def delete_working_hours(self, personnel_id: str, hour_id: str) -> None:
        ...

    @abstractmethod
    def add_schedule_exception(
        self, personnel_id: str, data: ScheduleExceptionCreate
    ) -> ScheduleException:
        """Create or replace the exception of ``data.day``."""

    @abstractmethod
    def list_schedule_exceptions(
        self,
        personnel_id: str,
        from_day: date | None = None,
        to_day: date | None = None,
    ) -> list[ScheduleException]:
        ...

    @abstractmethod
    def delete_schedule_exception(self, personnel_id: str, exception_id: str) -> None:
        ...
