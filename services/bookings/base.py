"""Booking service contract (abstract base class)."""
from __future__ import annotations

from abc import abstractmethod
from collections.abc import Iterator
from datetime import datetime

from services.bookings.models import (
    Booking,
    BookingCreate,
    BookingQuery,
    BookingStatus,
    CancelledBy,
)
from services.pagination import DEFAULT_LIMIT, Page
from services.shared.base_service import BaseService


class AbstractBookingService(BaseService):
    """Booking use cases. Implemented by ``services.bookings.service.BookingService``."""

    @abstractmethod
    def create(self, data: BookingCreate) -> Booking:
        ...

    @abstractmethod
    def transition(
        self,
        booking_id: str,
        status: BookingStatus,
        cancelled_by: CancelledBy | None = None,
        reason: str | None = None,
    ) -> Booking:
        ...

    @abstractmethod
    def cancel(
        self, booking_id: str, cancelled_by: CancelledBy, reason: str | None = None
    ) -> Booking:
        """Cancel (never delete) a booking; the slot is freed and ``booking.cancelled`` fires."""

    @abstractmethod
    def reschedule(self, booking_id: str, start: datetime) -> Booking: ...

    @abstractmethod
    def expire_stale_holds(self, batch_size: int = 500) -> int:
        """Cancel every ``held`` booking whose confirmation window has ended."""

    @abstractmethod
    def list_confirmed_starting_between(
        self, after: datetime, until: datetime, batch_size: int = 200
    ) -> Iterator[Booking]:
        """Stream confirmed bookings with ``after < start <= until`` (keyset-paged)."""

    @abstractmethod
    def get(self, booking_id: str) -> Booking: ...

    @abstractmethod
    def list_all(
        self, query: BookingQuery, cursor: str | None = None, limit: int = DEFAULT_LIMIT
    ) -> Page[Booking]:
        """Bookings in calendar order (by start time)."""
