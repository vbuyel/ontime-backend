from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from backend.services.catalog import CatalogService
from backend.services.personnel import PersonnelService, Resource


class Slot(BaseModel):
    resource_id: str
    start: datetime
    end: datetime


IsOccupied = Callable[[str, datetime, datetime], bool]


class AvailabilityService:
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
        result: list[Slot] = []
        length = timedelta(
            minutes=offered.duration_minutes + offered.buffer_minutes
        )
        for resource in self.personnel.eligible(service_id):
            result.extend(self._resource_slots(resource, day, length))
        return result

    def _resource_slots(
        self, resource: Resource, day: date, length: timedelta
    ) -> list[Slot]:
        current = datetime.combine(day, resource.work_start, timezone.utc)
        work_end = datetime.combine(day, resource.work_end, timezone.utc)
        slots: list[Slot] = []
        while current + length <= work_end:
            end = current + length
            if not self.is_occupied(resource.id, current, end):
                slots.append(Slot(resource_id=resource.id, start=current, end=end))
            current += timedelta(minutes=30)
        return slots

    def require_slot(
        self, service_id: str, resource_id: str, start: datetime
    ) -> Slot:
        if start.tzinfo is None:
            raise HTTPException(422, "start must include a timezone")
        normalized = start.astimezone(timezone.utc)
        for slot in self.slots(service_id, normalized.date()):
            if slot.resource_id == resource_id and slot.start == normalized:
                return slot
        raise HTTPException(409, "Time slot is unavailable")


def build_router(service: AvailabilityService) -> APIRouter:
    router = APIRouter(prefix="/availability", tags=["availability"])

    @router.get("", response_model=list[Slot])
    def list_slots(
        service_id: str,
        day: date = Query(),
    ) -> list[Slot]:
        return service.slots(service_id, day)

    return router
