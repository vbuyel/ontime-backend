"""Booking domain models."""
from __future__ import annotations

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


class PaymentType(StrEnum):
    """Every booking saves or charges a card. There is no card-free type."""

    PAY_NOW = "pay_now"  # service + user fee now; the fee is not charged again
    PAY_LATER = "pay_later"  # fee now if within 5h, otherwise save the card and charge the fee at T-5h
    CASH = "cash"  # same fee timing as pay_later; the service itself is paid in cash


class BookingCreate(BaseModel):
    customer_id: UUIDStr
    service_id: UUIDStr
    personnel_id: UUIDStr
    start: datetime
    payment_type: PaymentType = PaymentType.PAY_LATER
    # pay_later / cash: keep the card for future bookings or use it for this one only (A.11).
    remember_card: bool = False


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
