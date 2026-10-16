"""Names of the booking lifecycle events (written to the outbox with each change)."""
from __future__ import annotations

BOOKING_EVENTS = (
    "booking.held",
    "booking.confirmed",
    "booking.rescheduled",
    "booking.cancelled",
    "booking.completed",
    "booking.no_show",
    "booking.expired",
)
ENDED_EVENTS = ("booking.cancelled", "booking.expired")
