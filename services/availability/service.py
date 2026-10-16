"""Availability domain service: combines service rules, master schedules, existing
bookings and external calendars into bookable slots."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from services.availability.base import AbstractAvailabilityService
from services.catalog.base import AbstractCatalogService
from services.catalog.models import OfferedService
from services.exceptions import SlotConflictError, ValidationError
from services.organizations.base import AbstractOrganizationService
from services.organizations.models import Organization
from services.personnel.base import AbstractPersonnelService
from services.personnel.models import Personnel

from .grid import DayWindow, SlotGrid
from .models import CalendarUnavailable, Clock, Slot
from .ports import AbstractExternalCalendar, AbstractOccupancy, Interval, NoExternalCalendar


def _utc_now() -> datetime:
    return datetime.now(UTC)


class AvailabilityService(AbstractAvailabilityService):
    def __init__(
        self,
        catalog: AbstractCatalogService,
        personnel: AbstractPersonnelService,
        organizations: AbstractOrganizationService,
        occupancy: AbstractOccupancy,
        external: AbstractExternalCalendar | None = None,
        clock: Clock = _utc_now,
    ) -> None:
        self.catalog = catalog
        self.personnel = personnel
        self.organizations = organizations
        self._occupancy = occupancy
        self._external = external or NoExternalCalendar()
        self._clock = clock

    def slots(
        self,
        service_id: str,
        day: date,
        *,
        personnel_id: str | None = None,
        exclude_booking_id: str | None = None,
    ) -> list[Slot]:
        """Free slots of *day* (an organization-local date), with the org's UTC offset."""
        offered = self.catalog.get(service_id)
        masters = self._masters(service_id, day, personnel_id) if offered.active else []
        if not masters:
            return []
        org = self.organizations.get(offered.organization_id)
        window = DayWindow.of(day, ZoneInfo(org.timezone))
        # One query for every booking window of the (local) day.
        occupied = self._occupancy.occupied(
            [m.id for m in masters], window.start, window.end, exclude_booking_id=exclude_booking_id
        )
        grid = self._grid(offered, org)
        return [slot for m in masters for slot in self._free(m, window, grid, occupied)]

    def _free(
        self,
        master: Personnel,
        window: DayWindow,
        grid: SlotGrid,
        occupied: dict[str, list[Interval]],
    ) -> list[Slot]:
        external = self._external_busy(master.id, window)
        if external is None:  # the connected calendar could not be read: skip the master
            return []
        return grid.slots(master, window, occupied.get(master.id, []) + external)

    def require_slot(
        self,
        service_id: str,
        personnel_id: str,
        start: datetime,
        exclude_booking_id: str | None = None,
    ) -> Slot:
        """Validate that *start* is a bookable slot of *personnel_id*.

        * naive / past / too-soon start, inactive service -> ``ValidationError`` (422);
        * outside working hours, day off, or occupied -> ``SlotConflictError`` (409).

        Pass *exclude_booking_id* when moving an existing booking so it does not
        collide with its own old slot.
        """
        if start.tzinfo is None:
            raise ValidationError("start must include a timezone")
        normalized = start.astimezone(UTC)
        local_day = self._bookable_day(service_id, normalized)
        candidates = self.slots(
            service_id, local_day, personnel_id=personnel_id, exclude_booking_id=exclude_booking_id
        )
        match = next((slot for slot in candidates if slot.start == normalized), None)
        if match is None:
            raise SlotConflictError("Time slot is unavailable")
        return match

    def _bookable_day(self, service_id: str, start: datetime) -> date:
        """The organization-local day of *start*, once service and lead time allow it."""
        offered = self.catalog.get(service_id)
        if not offered.active:
            raise ValidationError("Service is not active")
        org = self.organizations.get(offered.organization_id)
        self._check_lead_time(org, start)
        return start.astimezone(ZoneInfo(org.timezone)).date()

    def _masters(self, service_id: str, day: date, personnel_id: str | None) -> list[Personnel]:
        eligible = self.personnel.eligible(service_id, day=day)
        if personnel_id is None:
            return eligible
        return [m for m in eligible if m.id == personnel_id]

    def _grid(self, offered: OfferedService, org: Organization) -> SlotGrid:
        return SlotGrid(
            length=timedelta(minutes=offered.duration_minutes),
            step=timedelta(minutes=org.slot_step_minutes),
            earliest=self._earliest_start(org),
        )

    def _external_busy(self, personnel_id: str, window: DayWindow) -> list[Interval] | None:
        """Busy windows to subtract. ``None`` means skip this master for the day."""
        try:
            busy = self._external.busy(personnel_id, window.start, window.end, window.tz)
        except CalendarUnavailable:
            return None
        return busy or []

    def _check_lead_time(self, org: Organization, start: datetime) -> None:
        if start >= self._earliest_start(org):
            return
        if org.min_lead_minutes:
            raise ValidationError(
                f"Bookings must be made at least {org.min_lead_minutes} minutes in advance"
            )
        raise ValidationError("Cannot book a time in the past")

    def _earliest_start(self, org: Organization) -> datetime:
        return self._clock().astimezone(UTC) + timedelta(minutes=org.min_lead_minutes)
