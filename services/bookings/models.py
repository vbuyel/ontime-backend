"""Booking domain models."""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field

from services.shared.types import UUIDStr


class BookingStatus(StrEnum):
    HELD = "held"
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    EXPIRED = "expired"  # a hold nobody confirmed in time (distinct from a cancellation)
    NO_SHOW = "no_show"


class CancelledBy(StrEnum):
    CUSTOMER = "customer"
    BUSINESS = "business"
    SYSTEM = "system"


# Single source of truth for the booking state machine: target status -> the
# statuses it may be entered from. ``held`` / ``expired`` are never a manual target
# (``held`` is the initial state, ``expired`` is set by the hold-expiry logic).
ALLOWED_TRANSITIONS: dict[BookingStatus, frozenset[BookingStatus]] = {
    BookingStatus.CONFIRMED: frozenset({BookingStatus.HELD}),
    BookingStatus.CANCELLED: frozenset({BookingStatus.HELD, BookingStatus.CONFIRMED}),
    BookingStatus.COMPLETED: frozenset({BookingStatus.CONFIRMED}),
    BookingStatus.NO_SHOW: frozenset({BookingStatus.CONFIRMED}),
}

# Outcomes that only make sense once the appointment has started.
STARTED_ONLY: frozenset[BookingStatus] = frozenset(
    {BookingStatus.COMPLETED, BookingStatus.NO_SHOW}
)

# Statuses that still occupy the personnel's calendar.
ACTIVE_STATUSES: frozenset[BookingStatus] = frozenset(
    {BookingStatus.HELD, BookingStatus.CONFIRMED}
)


class BookingCreate(BaseModel):
    customer_id: UUIDStr
    service_id: UUIDStr
    personnel_id: UUIDStr
    start: datetime


class BookingCancel(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class Booking(BookingCreate):
    id: str
    organization_id: str
    end: datetime
    status: BookingStatus
    held_until: datetime | None = None
    cancelled_at: datetime | None = None
    cancelled_by: CancelledBy | None = None
    cancellation_reason: str | None = None
