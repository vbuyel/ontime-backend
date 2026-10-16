"""Values returned by the booking repository."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from services.shared.base_record import BaseRecord


@dataclass(frozen=True, kw_only=True)
class BookingRecord(BaseRecord):
    id: uuid.UUID
    organization_id: uuid.UUID
    customer_id: uuid.UUID
    service_id: uuid.UUID
    personnel_id: uuid.UUID
    start: datetime
    end: datetime
    status: str
    held_until: datetime | None
    cancelled_at: datetime | None
    cancelled_by: str | None
    cancellation_reason: str | None
    price_amount: float
    payment_type: str
    service_amount: Decimal
    platform_fee_amount: Decimal
    total_amount: Decimal
    payment_status: str
    remember_card: bool
    price_currency: str
    created_at: datetime


@dataclass(frozen=True, kw_only=True)
class NewBooking:
    """Everything the repository needs to insert a booking (and its outbox event)."""

    id: uuid.UUID
    organization_id: uuid.UUID
    customer_id: uuid.UUID
    service_id: uuid.UUID
    personnel_id: uuid.UUID
    starts_at: datetime
    ends_at: datetime
    price_amount: Decimal
    price_currency: str
    service_version: int
    status: str
    held_until: datetime | None
    payment: BookingPayment


@dataclass(frozen=True, kw_only=True)
class BookingPayment:
    payment_type: str
    service_amount: Decimal
    platform_fee_amount: Decimal
    total_amount: Decimal
    payment_status: str
    remember_card: bool


@dataclass(frozen=True, kw_only=True)
class BookingFilter:
    """Which bookings a list shows. ``starts_from`` inclusive, ``starts_to`` exclusive."""

    organization_id: uuid.UUID | None = None
    customer_id: uuid.UUID | None = None
    personnel_id: uuid.UUID | None = None
    statuses: tuple[str, ...] = ()
    starts_from: datetime | None = None
    starts_to: datetime | None = None


@dataclass(frozen=True, kw_only=True)
class StatusChange:
    """One step of the booking state machine, checked and applied under a row lock."""

    new_status: str
    allowed_from: frozenset[str]
    #: Outcomes such as ``completed`` / ``no_show`` are only valid once the visit began.
    require_started: bool = False
    cancelled_by: str | None = None
    reason: str | None = None
