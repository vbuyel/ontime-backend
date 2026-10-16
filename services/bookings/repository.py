"""Booking storage contract (abstract repository)."""
from __future__ import annotations

import uuid
from abc import abstractmethod
from datetime import datetime

from services.bookings.records import BookingFilter, BookingRecord, NewBooking, StatusChange
from services.pagination import DEFAULT_LIMIT
from services.shared.base_repository import BaseRepository


class AbstractBookingRepository(BaseRepository):
    """Booking storage. Implemented by ``database.repositories.booking.SqlBookingRepository``."""

    @abstractmethod
    def add(self, new: NewBooking) -> BookingRecord:
        ...

    @abstractmethod
    def set_status(self, booking_id: uuid.UUID, change: StatusChange) -> BookingRecord:
        """Confirming a ``held`` booking whose window has ended cancels it and fails with
        a conflict (the slot may already be offered to someone else)."""

    @abstractmethod
    def reschedule(
        self,
        booking_id: uuid.UUID,
        new_starts_at: datetime,
        new_ends_at: datetime,
        held_until: datetime | None = None,
    ) -> BookingRecord:
        ...

    @abstractmethod
    def get(self, booking_id: uuid.UUID) -> BookingRecord | None:
        ...

    @abstractmethod
    def list_all(
        self, where: BookingFilter, cursor: str | None = None, limit: int = DEFAULT_LIMIT
    ) -> tuple[list[BookingRecord], str | None]:
        """Bookings in calendar order (by start time), keyset-paginated on ``(starts_at, id)``."""

    @abstractmethod
    def get_occupied_intervals(
        self,
        personnel_ids: list[uuid.UUID],
        starts_at: datetime,
        ends_at: datetime,
        exclude_booking_id: uuid.UUID | None = None,
    ) -> dict[uuid.UUID, list[tuple[datetime, datetime]]]:
        """Live booking windows of several masters in one round trip
        (``ix_bookings_active_personnel_window`` serves an index-only scan)."""

    @abstractmethod
    def list_confirmed_starting_between(
        self,
        after: datetime,
        until: datetime,
        *,
        cursor: tuple[datetime, uuid.UUID] | None = None,
        limit: int = 200,
    ) -> list[BookingRecord]:
        """Confirmed bookings with ``after < starts_at <= until``, keyset-paged."""

    @abstractmethod
    def expire_stale_holds(self, limit: int = 500) -> int:
        """Cancel up to *limit* ``held`` bookings whose confirmation window ended."""
