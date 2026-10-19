"""Free slots inside a wished-for window."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from services.availability.base import AbstractAvailabilityService
from services.availability.models import Slot
from services.catalog.base import AbstractCatalogService
from services.organizations.base import AbstractOrganizationService


class WindowFinder:
    def __init__(
        self,
        availability: AbstractAvailabilityService,
        catalog: AbstractCatalogService,
        organizations: AbstractOrganizationService,
    ) -> None:
        self._availability = availability
        self._catalog = catalog
        self._organizations = organizations

    def free(
        self, service_id: str, personnel_id: str | None, start: datetime, end: datetime
    ) -> list[Slot]:
        """Bookable slots starting within ``[start, end]``, earliest first."""
        offered = self._catalog.get(service_id)
        tz = ZoneInfo(self._organizations.get(offered.organization_id).timezone)
        days = sorted({start.astimezone(tz).date(), end.astimezone(tz).date()})
        slots = [
            slot
            for day in days
            for slot in self._availability.slots(service_id, day, personnel_id=personnel_id)
        ]
        return sorted((s for s in slots if start <= s.start <= end), key=lambda s: s.start)
