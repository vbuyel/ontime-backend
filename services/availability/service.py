"""Availability domain service."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from services.catalog.service import CatalogService
from services.exceptions import SlotConflictError, ValidationError
from services.personnel.models import Personnel
from services.personnel.service import PersonnelService
from .models import IsOccupied, Slot


class AvailabilityService:
    """
    Combines service rules, personnel schedules, and existing bookings to
    produce valid appointment slots for a given day.
    """

    def __init__(
        self,
        catalog: CatalogService,
        personnel: PersonnelService,
        is_occupied: IsOccupied,
    ) -> None:
        self.catalog = catalog
        self.personnel = personnel
        self.is_occupied = is_occupied

    def slots(self, service_id: str, day: date) -> list[Slot]:
        offered = self.catalog.get(service_id)
        length = timedelta(minutes=offered.duration_minutes)
        result: list[Slot] = []
        # Pass *day* so the repository returns day-specific working hours.
        for resource in self.personnel.eligible(service_id, day=day):
            result.extend(self._resource_slots(resource, day, length))
        return result

    def _resource_slots(
        self, personnel: Personnel, day: date, length: timedelta
    ) -> list[Slot]:
        current = datetime.combine(day, personnel.work_start, timezone.utc)
        work_end = datetime.combine(day, personnel.work_end, timezone.utc)
        slots: list[Slot] = []
        while current + length <= work_end:
            end = current + length
            if not self.is_occupied(personnel.id, current, end):
                slots.append(
                    Slot(personnel_id=personnel.id, start=current, end=end)
                )
            current += timedelta(minutes=30)
        return slots

    def require_slot(
        self, service_id: str, personnel_id: str, start: datetime
    ) -> Slot:
        if start.tzinfo is None:
            raise ValidationError("start must include a timezone")
        normalized = start.astimezone(timezone.utc)
        for slot in self.slots(service_id, normalized.date()):
            if slot.personnel_id == personnel_id and slot.start == normalized:
                return slot
        raise SlotConflictError("Time slot is unavailable")
