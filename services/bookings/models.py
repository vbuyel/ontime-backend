"""Booking domain models."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, Field

from services.shared.types import UUIDStr


class BookingStatus(StrEnum):
    HELD = "held"
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    EXPIRED = "expired"  # legacy; a missed confirmation window is now a cancellation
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


class PaymentType(StrEnum):
    """Chosen when the client books. The card is charged once, after the admin confirms."""

    ON_SITE = "on_site"  # на месте: platform fee only; the service is paid at the venue
    PREPAID = "prepaid"  # заранее: service price plus the platform fee


class BookingCreate(BaseModel):
    customer_id: UUIDStr
    service_id: UUIDStr
    personnel_id: UUIDStr
    start: datetime
    payment_type: PaymentType
    # Keep the card after the one charge, or use it for this booking only.
    remember_card: bool = False


class BookingCancel(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class BookingReschedule(BaseModel):
    start: datetime


class Booking(BookingCreate):
    id: str
    organization_id: str
    end: datetime
    status: BookingStatus
    # Confirmation deadline. ``held_until`` is UTC; ``confirm_until_msk`` is the
    # same instant in Europe/Moscow — the clock time shown to the admin.
    held_until: datetime | None = None
    confirm_until_msk: datetime | None = None
    cancelled_at: datetime | None = None
    cancelled_by: CancelledBy | None = None
    cancellation_reason: str | None = None
    service_amount: Decimal | None = None
    platform_fee_amount: Decimal | None = None
    total_amount: Decimal | None = None
    currency: str
    payment_status: str = "not_required"


class PaymentInstructions(BaseModel):
    """What the client needs to finish paying (Stripe.js ``confirmPayment`` / ``confirmSetup``)."""

    intent_type: str  # "payment_intent" | "setup_intent"
    client_secret: str


class BookingCreated(Booking):
    payment: PaymentInstructions | None = None


@dataclass(frozen=True, kw_only=True)
class BookingQuery:
    """Filters of a booking list, as the API receives them."""

    organization_id: str | None = None
    customer_id: str | None = None
    personnel_id: str | None = None
    statuses: Sequence[BookingStatus] | None = None
    starts_from: datetime | None = None
    starts_to: datetime | None = None
