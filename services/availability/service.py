"""Availability domain service."""
from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from services.catalog.service import CatalogService
from services.exceptions import SlotConflictError, ValidationError
from services.organizations.models import Organization
from services.organizations.service import OrganizationService
from services.personnel.models import Personnel
from services.personnel.service import PersonnelService

from .models import CalendarUnavailable, Clock, ExternalBusy, GetOccupiedIntervals, Slot


def _utc_now() -> datetime:
    return datetime.now(UTC)


class AvailabilityService:
    """
    Combines service rules, personnel schedules, and existing bookings to
    produce valid appointment slots for a given day.

    All wall-clock rules (working hours, "which day is it") are interpreted in the
    organization's timezone; slots are computed and compared in UTC so that DST
    transitions never produce duplicate or missing slots.
    """

    def __init__(
        self,
        catalog: CatalogService,
        personnel: PersonnelService,
        organizations: OrganizationService,
        get_occupied_intervals: GetOccupiedIntervals,
        clock: Clock = _utc_now,
    ) -> None:
        self.catalog = catalog
        self.personnel = personnel
        self.organizations = organizations
        self._get_occupied_intervals = get_occupied_intervals
        self._clock = clock
        self._external_busy: ExternalBusy | None = None

    def set_external_busy(self, lookup: ExternalBusy) -> None:
        """Late-bound Google Calendar occupancy. Wired after the calendar service exists."""
        self._external_busy = lookup

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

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
        if not offered.active:
            return []

        org = self.organizations.get(offered.organization_id)
        tz = ZoneInfo(org.timezone)
        length = timedelta(minutes=offered.duration_minutes)

        eligible = self.personnel.eligible(service_id, day=day)
        if personnel_id is not None:
            eligible = [r for r in eligible if r.id == personnel_id]
        if not eligible:
            return []

        # One query for every booking window of the (local) day.
        day_start = datetime.combine(day, time.min, tz).astimezone(UTC)
        day_end = datetime.combine(day + timedelta(days=1), time.min, tz).astimezone(UTC)
        occupied_map = self._get_occupied_intervals(
            [r.id for r in eligible], day_start, day_end, exclude_booking_id=exclude_booking_id
        )

        earliest = self._earliest_start(org)
        result: list[Slot] = []
        for resource in eligible:
            external = self._external_intervals(resource.id, day_start, day_end, tz)
            if external is None:
                continue  # calendar is connected, but Google could not be read
            result.extend(
                self._resource_slots(
                    resource,
                    day,
                    tz,
                    length,
                    timedelta(minutes=org.slot_step_minutes),
                    earliest,
                    occupied_map.get(resource.id, []) + external,
                )
            )
        return result

    def _external_intervals(
        self, personnel_id: str, start: datetime, end: datetime, tz: ZoneInfo
    ) -> list[tuple[datetime, datetime]] | None:
        """Busy windows to subtract. ``None`` means skip this master for the day."""
        if self._external_busy is None:
            return []
        try:
            busy = self._external_busy(personnel_id, start, end, tz)
        except CalendarUnavailable:
            return None
        return busy or []

    def require_slot(
        self,
        service_id: str,
        personnel_id: str,
        start: datetime,
        exclude_booking_id: str | None = None,
    ) -> Slot:
        """Validate that *start* is a bookable slot of *personnel_id*.

        * naive / past / too-soon start -> ``ValidationError`` (422);
        * inactive service -> ``ValidationError`` (422);
        * outside working hours, day off, or occupied -> ``SlotConflictError`` (409).

        Pass *exclude_booking_id* when moving an existing booking so it does not
        collide with its own old slot.
        """
        if start.tzinfo is None:
            raise ValidationError("start must include a timezone")
        normalized = start.astimezone(UTC)

        offered = self.catalog.get(service_id)
        if not offered.active:
            raise ValidationError("Service is not active")

        org = self.organizations.get(offered.organization_id)
        if normalized < self._earliest_start(org):
            if org.min_lead_minutes:
                raise ValidationError(
                    f"Bookings must be made at least {org.min_lead_minutes} minutes in advance"
                )
            raise ValidationError("Cannot book a time in the past")

        local_day = normalized.astimezone(ZoneInfo(org.timezone)).date()
        for slot in self.slots(
            service_id,
            local_day,
            personnel_id=personnel_id,
            exclude_booking_id=exclude_booking_id,
        ):
            if slot.start == normalized:
                return slot
        raise SlotConflictError("Time slot is unavailable")

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _earliest_start(self, org: Organization) -> datetime:
        return self._clock().astimezone(UTC) + timedelta(minutes=org.min_lead_minutes)

    @staticmethod
    def _resource_slots(
        personnel: Personnel,
        day: date,
        tz: ZoneInfo,
        length: timedelta,
        step: timedelta,
        earliest: datetime,
        occupied_intervals: list[tuple[datetime, datetime]],
    ) -> list[Slot]:
        current = datetime.combine(day, personnel.work_start, tz).astimezone(UTC)
        work_end = datetime.combine(day, personnel.work_end, tz).astimezone(UTC)
        slots: list[Slot] = []
        while current + length <= work_end:
            end = current + length
            if current >= earliest and not any(
                b_start < end and b_end > current for b_start, b_end in occupied_intervals
            ):
                slots.append(
                    Slot(
                        personnel_id=personnel.id,
                        start=current.astimezone(tz),
                        end=end.astimezone(tz),
                    )
                )
            current += step
        return slots
