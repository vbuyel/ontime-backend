"""Template variables for booking messages.

Name and timezone lookups degrade gracefully: a failed lookup must not stop the
message, it falls back to the raw identifier (or the booking's UTC time).
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from services.bookings.models import Booking
from services.catalog.base import AbstractCatalogService
from services.customers.models import Customer
from services.exceptions import DomainError
from services.organizations.base import AbstractOrganizationService
from services.personnel.base import AbstractPersonnelService

from .base import AbstractBookingContext


class BookingContext(AbstractBookingContext):
    def __init__(
        self,
        catalog: AbstractCatalogService | None = None,
        personnel: AbstractPersonnelService | None = None,
        organizations: AbstractOrganizationService | None = None,
    ) -> None:
        self._catalog = catalog
        self._personnel = personnel
        self._organizations = organizations

    def build(self, booking: Booking, customer: Customer) -> dict[str, str]:
        local_start = self._local(booking.start, booking.organization_id)
        name = f"{customer.first_name} {customer.last_name}".strip() or "Customer"
        return {
            "booking_id": booking.id,
            "customer_name": name,
            "service_name": self._service_name(booking.service_id),
            "personnel_name": self._personnel_name(booking.personnel_id),
            "date": local_start.strftime("%Y-%m-%d"),
            "time": local_start.strftime("%H:%M %Z"),
            "new_date": local_start.strftime("%Y-%m-%d"),
            "new_time": local_start.strftime("%H:%M %Z"),
        }

    def _local(self, start: datetime, organization_id: str | None) -> datetime:
        tz = self._organization_tz(organization_id)
        return start.astimezone(tz) if tz is not None else start

    def _service_name(self, service_id: str) -> str:
        if self._catalog is None:
            return service_id
        try:
            return self._catalog.get(service_id, include_deleted=True).name
        except DomainError:
            return service_id

    def _personnel_name(self, personnel_id: str) -> str:
        if self._personnel is None:
            return personnel_id
        try:
            return self._personnel.get(personnel_id, include_deleted=True).name
        except DomainError:
            return personnel_id

    def _organization_tz(self, organization_id: str | None) -> ZoneInfo | None:
        if self._organizations is None or not isinstance(organization_id, str):
            return None
        try:
            org = self._organizations.get(organization_id, include_deleted=True)
            return ZoneInfo(org.timezone)
        except (DomainError, ValueError, OSError):
            return None
