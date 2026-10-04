"""Personnel domain service."""
from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from services.exceptions import ConflictError, NotFoundError
from services.organizations.service import OrganizationService
from services.pagination import DEFAULT_LIMIT, Page

from .models import (
    Personnel,
    PersonnelCreate,
    ScheduleException,
    ScheduleExceptionCreate,
    WorkingHours,
    WorkingHoursReplace,
)
from .protocols import PersonnelStore


class PersonnelService:
    def __init__(
        self, organizations: OrganizationService, store: PersonnelStore
    ) -> None:
        self._orgs = organizations
        self._store = store
        self._usage_sync: Callable[[str], None] | None = None

    def set_usage_sync(self, sync: Callable[[str], None]) -> None:
        """Called after a master is added or retired so the monthly bill can follow."""
        self._usage_sync = sync

    def create(self, data: PersonnelCreate) -> Personnel:
        self._orgs.get(data.organization_id)
        raw = self._store.add(
            personnel_id=uuid.uuid4(),
            organization_id=uuid.UUID(data.organization_id),
            name=data.name,
            service_ids={uuid.UUID(sid) for sid in data.service_ids},
            work_start=data.work_start,
            work_end=data.work_end,
        )
        self._notify(data.organization_id)
        return self._to_domain(raw)

    def get(self, item_id: str, *, include_deleted: bool = False) -> Personnel:
        """A live master; retired ones are 404 unless ``include_deleted`` (e-mail context)."""
        try:
            pk = uuid.UUID(item_id)
        except ValueError:
            raise NotFoundError("Personnel not found") from None
        raw = self._store.get(pk, include_deleted=include_deleted)
        if raw is None:
            raise NotFoundError("Personnel not found") from None
        return self._to_domain(raw)

    def update(self, item_id: str, changes: dict[str, Any]) -> Personnel:
        raw = self._store.update(self._require_uuid(item_id), changes)
        if raw is None:
            raise NotFoundError("Personnel not found")
        return self._to_domain(raw)

    def replace_services(self, item_id: str, service_ids: set[str]) -> Personnel:
        """Replace the master's services; 409 if a removed one has live future bookings."""
        raw = self._store.replace_services(
            self._require_uuid(item_id), {uuid.UUID(sid) for sid in service_ids}
        )
        if raw is None:
            raise NotFoundError("Personnel not found")
        return self._to_domain(raw)

    def remove_service(self, item_id: str, service_id: str) -> None:
        sid = self._parse_uuid(service_id)
        if sid is None or not self._store.remove_service(self._require_uuid(item_id), sid):
            raise NotFoundError("Service is not assigned to this master")

    def delete(self, item_id: str) -> None:
        """Retire a master; 409 while live future bookings exist (open question A.3)."""
        existing = self.get(item_id)
        if not self._store.soft_delete(self._require_uuid(item_id)):
            raise NotFoundError("Personnel not found")
        self._notify(existing.organization_id)

    def _notify(self, organization_id: str) -> None:
        if self._usage_sync is not None:
            self._usage_sync(organization_id)

    def list_all(
        self,
        organization_id: str | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> Page[Personnel]:
        org_uuid = uuid.UUID(organization_id) if organization_id else None
        items, next_cursor = self._store.list_all(
            organization_id=org_uuid, cursor=cursor, limit=limit
        )
        return Page(
            items=[self._to_domain(r) for r in items],
            next_cursor=next_cursor,
            limit=limit,
        )

    def eligible(self, service_id: str, day: date | None = None) -> list[Personnel]:
        """Return personnel eligible for *service_id*, optionally filtered by *day*."""
        try:
            sid = uuid.UUID(service_id)
        except ValueError:
            return []
        return [self._to_domain(r) for r in self._store.eligible(sid, day)]

    # ------------------------------------------------------------------
    # Working hours
    # ------------------------------------------------------------------

    def list_working_hours(self, personnel_id: str) -> list[WorkingHours]:
        pk = self._require_uuid(personnel_id)
        self.get(personnel_id)
        return [self._hours_to_domain(r) for r in self._store.list_working_hours(pk)]

    def replace_working_hours(
        self, personnel_id: str, data: WorkingHoursReplace
    ) -> list[WorkingHours]:
        pk = self._require_uuid(personnel_id)
        self.get(personnel_id)
        raw = self._store.replace_working_hours(
            pk, [(h.weekday, h.work_start, h.work_end) for h in data.hours]
        )
        return [self._hours_to_domain(r) for r in raw]

    def delete_working_hours(self, personnel_id: str, hour_id: str) -> None:
        pk = self._require_uuid(personnel_id)
        hid = self._parse_uuid(hour_id)
        if hid is None or not self._store.delete_working_hours(pk, hid):
            raise NotFoundError("Working hours entry not found")

    # ------------------------------------------------------------------
    # Schedule exceptions
    # ------------------------------------------------------------------

    def add_schedule_exception(
        self, personnel_id: str, data: ScheduleExceptionCreate
    ) -> ScheduleException:
        """Create or replace the exception of ``data.day``.

        Open question A.3 is resolved conservatively: an exception that would leave
        an active booking outside the working window is rejected (409) — the business
        must reschedule or cancel those bookings first.
        """
        pk = self._require_uuid(personnel_id)
        member = self.get(personnel_id)
        tz = ZoneInfo(self._orgs.get(member.organization_id).timezone)

        day_start = datetime.combine(data.day, time.min, tz).astimezone(UTC)
        day_end = datetime.combine(data.day + timedelta(days=1), time.min, tz).astimezone(UTC)
        if data.unavailable:
            blocked = self._store.has_active_bookings(pk, day_start, day_end)
        else:
            assert data.work_start is not None and data.work_end is not None
            open_from = datetime.combine(data.day, data.work_start, tz).astimezone(UTC)
            open_to = datetime.combine(data.day, data.work_end, tz).astimezone(UTC)
            blocked = self._store.has_active_bookings(
                pk, day_start, open_from
            ) or self._store.has_active_bookings(pk, open_to, day_end)
        if blocked:
            raise ConflictError(
                "Active bookings exist outside the new schedule; reschedule or cancel them first"
            )

        raw = self._store.add_schedule_exception(
            pk, data.day, data.unavailable, data.work_start, data.work_end
        )
        if raw is None:
            raise NotFoundError("Personnel not found")
        return self._exception_to_domain(raw)

    def list_schedule_exceptions(
        self,
        personnel_id: str,
        from_day: date | None = None,
        to_day: date | None = None,
    ) -> list[ScheduleException]:
        pk = self._require_uuid(personnel_id)
        self.get(personnel_id)
        raw = self._store.list_schedule_exceptions(pk, from_day, to_day)
        return [self._exception_to_domain(r) for r in raw]

    def delete_schedule_exception(self, personnel_id: str, exception_id: str) -> None:
        pk = self._require_uuid(personnel_id)
        eid = self._parse_uuid(exception_id)
        if eid is None or not self._store.delete_schedule_exception(pk, eid):
            raise NotFoundError("Schedule exception not found")

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_uuid(value: str) -> uuid.UUID | None:
        try:
            return uuid.UUID(value)
        except ValueError:
            return None

    @classmethod
    def _require_uuid(cls, value: str) -> uuid.UUID:
        parsed = cls._parse_uuid(value)
        if parsed is None:
            raise NotFoundError("Personnel not found")
        return parsed

    @staticmethod
    def _hours_to_domain(raw: dict) -> WorkingHours:
        return WorkingHours(
            id=str(raw["id"]),
            weekday=raw["weekday"],
            work_start=raw["work_start"],
            work_end=raw["work_end"],
        )

    @staticmethod
    def _exception_to_domain(raw: dict) -> ScheduleException:
        return ScheduleException(
            id=str(raw["id"]),
            personnel_id=str(raw["personnel_id"]),
            day=raw["day"],
            unavailable=raw["unavailable"],
            work_start=raw["work_start"],
            work_end=raw["work_end"],
        )

    @staticmethod
    def _to_domain(raw: dict) -> Personnel:
        return Personnel(
            id=str(raw["id"]),
            organization_id=str(raw["organization_id"]),
            name=raw["name"],
            bio=raw.get("bio", ""),
            rating_avg=raw.get("rating_avg", 0.0),
            rating_count=raw.get("rating_count", 0),
            service_ids={str(sid) for sid in raw["service_ids"]},
            work_start=raw["work_start"],
            work_end=raw["work_end"],
        )
