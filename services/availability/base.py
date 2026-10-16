"""Availability service contract (abstract base class)."""
from __future__ import annotations

from abc import abstractmethod
from datetime import date, datetime

from services.availability.models import Slot
from services.shared.base_service import BaseService


class AbstractAvailabilityService(BaseService):
    """Availability use cases.

    Implemented by ``services.availability.service.AvailabilityService``.
    """

    @abstractmethod
    def slots(
        self,
        service_id: str,
        day: date,
        *,
        personnel_id: str | None = None,
        exclude_booking_id: str | None = None,
    ) -> list[Slot]:
        """Free slots of *day* (an organization-local date), with the org's UTC offset."""

    @abstractmethod
    def require_slot(
        self,
        service_id: str,
        personnel_id: str,
        start: datetime,
        exclude_booking_id: str | None = None,
    ) -> Slot:
        """Validate that *start* is a bookable slot of *personnel_id*."""
