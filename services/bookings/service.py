"""Booking domain service."""
from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from core.config import settings
from services.availability.base import AbstractAvailabilityService
from services.availability.models import Slot
from services.catalog.base import AbstractCatalogService
from services.catalog.models import OfferedService
from services.customers.base import AbstractCustomerService
from services.exceptions import ConflictError, NotFoundError, ValidationError
from services.logging import get_logger
from services.pagination import DEFAULT_LIMIT, Page
from services.payments.money import money, user_fee
from services.personnel.base import AbstractPersonnelService

from .base import AbstractBookingService
from .models import (
    ACTIVE_STATUSES,
    ALLOWED_TRANSITIONS,
    STARTED_ONLY,
    Booking,
    BookingCreate,
    BookingQuery,
    BookingStatus,
    CancelledBy,
    PaymentType,
)
from .ports import AbstractBookingPolicy
from .records import BookingFilter, BookingPayment, BookingRecord, NewBooking, StatusChange
from .repository import AbstractBookingRepository

log = get_logger(__name__)

_MSK = ZoneInfo("Europe/Moscow")


def confirmation_deadline(now: datetime, starts_at: datetime) -> datetime:
    """When the admin must have confirmed, or the booking is cancelled.

    ``(start - now) * booking_confirmation_ratio`` (default 0.9) is the window.
    The deadline is ``now`` plus that window: 90% of the time left until the visit.
    """
    current = now.astimezone(UTC)
    start = starts_at.astimezone(UTC)
    remaining = start - current
    if remaining.total_seconds() <= 0:
        raise ValidationError("The visit must start in the future")
    return current + remaining * settings.booking_confirmation_ratio


def as_moscow(instant: datetime | None) -> datetime | None:
    """The same instant in Europe/Moscow, for the admin confirmation clock."""
    if instant is None:
        return None
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=UTC)
    return instant.astimezone(_MSK)


class BookingCatalog:
    """The three services a booking refers to (one argument instead of three)."""

    def __init__(
        self,
        catalog: AbstractCatalogService,
        customers: AbstractCustomerService,
        personnel: AbstractPersonnelService,
    ) -> None:
        self.catalog = catalog
        self.customers = customers
        self.personnel = personnel


class BookingService(AbstractBookingService):
    def __init__(
        self,
        refs: BookingCatalog,
        availability: AbstractAvailabilityService,
        policy: AbstractBookingPolicy,
        store: AbstractBookingRepository,
    ) -> None:
        self._refs = refs
        self._availability = availability
        self._policy = policy
        self._store = store

    # --- create -----------------------------------------------------------
    def create(self, data: BookingCreate) -> Booking:
        offered = self._bookable_service(data)
        # A user-friendly pre-check; the EXCLUDE constraint is the true ACID guarantee.
        slot = self._availability.require_slot(data.service_id, data.personnel_id, data.start)
        org_id = uuid.UUID(offered.organization_id)
        self._policy.check(org_id, data.payment_type.value)
        # ACID write: booking row + outbox event (``booking.held``) in one transaction;
        # the relay worker delivers the event.
        raw = self._store.add(_new_booking(data, offered, slot))
        log.info(
            "booking.created",
            booking_id=str(raw.id),
            organization_id=str(org_id),
            status=BookingStatus.HELD,
        )
        return _to_domain(raw)

    def _bookable_service(self, data: BookingCreate) -> OfferedService:
        """Check that the referenced service, client and master exist and fit together."""
        offered = self._refs.catalog.get(data.service_id)
        self._refs.customers.get(data.customer_id)
        resource = self._refs.personnel.get(data.personnel_id)
        if not offered.active:
            raise ValidationError("Service is not active")
        if offered.organization_id != resource.organization_id:
            raise ValidationError("Service and personnel belong to different organizations")
        return offered

    # --- state machine ------------------------------------------------------
    def transition(
        self,
        booking_id: str,
        status: BookingStatus,
        cancelled_by: CancelledBy | None = None,
        reason: str | None = None,
    ) -> Booking:
        change = _status_change(status, cancelled_by, reason)
        raw = self._store.set_status(_parse_id(booking_id), change)
        log.info(
            "booking.transitioned",
            booking_id=booking_id,
            status=status,
            organization_id=str(raw.organization_id),
        )
        return _to_domain(raw)

    def cancel(
        self, booking_id: str, cancelled_by: CancelledBy, reason: str | None = None
    ) -> Booking:
        """Cancel (never delete) a booking; the slot is freed and ``booking.cancelled`` fires."""
        return self.transition(
            booking_id, BookingStatus.CANCELLED, cancelled_by=cancelled_by, reason=reason
        )

    def reschedule(self, booking_id: str, start: datetime) -> Booking:
        raw = self._require(booking_id)
        status = BookingStatus(raw.status)
        if status not in ACTIVE_STATUSES:
            raise ConflictError("Only active bookings can be rescheduled")
        # Same rules as creation; the booking being moved is excluded from the overlap check.
        slot = self._availability.require_slot(
            str(raw.service_id), str(raw.personnel_id), start, exclude_booking_id=booking_id
        )
        deadline = _hold_deadline(status, slot)
        start_utc, end_utc = slot.start.astimezone(UTC), slot.end.astimezone(UTC)
        updated = self._store.reschedule(raw.id, start_utc, end_utc, held_until=deadline)
        log.info(
            "booking.rescheduled",
            booking_id=booking_id,
            new_starts_at=slot.start.isoformat(),
            new_ends_at=slot.end.isoformat(),
            organization_id=str(raw.organization_id),
        )
        return _to_domain(updated)

    # --- background jobs (worker) ---------------------------------------------
    def expire_stale_holds(self, batch_size: int = 500) -> int:
        """Cancel every ``held`` booking whose confirmation window has ended."""
        total = 0
        while True:
            cancelled = self._store.expire_stale_holds(batch_size)
            total += cancelled
            if cancelled < batch_size:
                break
        if total:
            log.info("booking.confirmation_timeout", count=total)
        return total

    def list_confirmed_starting_between(
        self, after: datetime, until: datetime, batch_size: int = 200
    ) -> Iterator[Booking]:
        """Stream confirmed bookings with ``after < start <= until`` (keyset-paged)."""
        cursor: tuple[datetime, uuid.UUID] | None = None
        while True:
            rows = self._store.list_confirmed_starting_between(
                after, until, cursor=cursor, limit=batch_size
            )
            yield from (_to_domain(raw) for raw in rows)
            if len(rows) < batch_size:
                return
            cursor = (rows[-1].start, rows[-1].id)

    # --- reads ----------------------------------------------------------------
    def get(self, booking_id: str) -> Booking:
        return _to_domain(self._require(booking_id))

    def list_all(
        self, query: BookingQuery, cursor: str | None = None, limit: int = DEFAULT_LIMIT
    ) -> Page[Booking]:
        """Bookings in calendar order (by start time)."""
        items, next_cursor = self._store.list_all(_to_filter(query), cursor=cursor, limit=limit)
        return Page(items=[_to_domain(r) for r in items], next_cursor=next_cursor, limit=limit)

    def _require(self, booking_id: str) -> BookingRecord:
        raw = self._store.get(_parse_id(booking_id))
        if raw is None:
            raise NotFoundError("Booking not found")
        return raw


def _hold_deadline(status: BookingStatus, slot: Slot) -> datetime | None:
    """A moved ``held`` booking gets a new confirmation deadline."""
    if status != BookingStatus.HELD:
        return None
    return confirmation_deadline(datetime.now(UTC), slot.start)


def _status_change(
    status: BookingStatus, cancelled_by: CancelledBy | None, reason: str | None
) -> StatusChange:
    allowed = ALLOWED_TRANSITIONS.get(status)
    if allowed is None:
        raise ValidationError(f"Unknown target status '{status}'")
    is_cancel = status == BookingStatus.CANCELLED
    return StatusChange(
        new_status=status.value,
        allowed_from=frozenset(s.value for s in allowed),
        require_started=status in STARTED_ONLY,
        cancelled_by=(cancelled_by or CancelledBy.BUSINESS).value if is_cancel else None,
        reason=reason if is_cancel else None,
    )


def _parse_id(booking_id: str) -> uuid.UUID:
    try:
        return uuid.UUID(booking_id)
    except ValueError:
        raise NotFoundError("Booking not found") from None


def _new_booking(data: BookingCreate, offered: OfferedService, slot: Slot) -> NewBooking:
    return NewBooking(
        id=uuid.uuid4(),
        organization_id=uuid.UUID(offered.organization_id),
        customer_id=uuid.UUID(data.customer_id),
        service_id=uuid.UUID(data.service_id),
        personnel_id=uuid.UUID(data.personnel_id),
        starts_at=slot.start.astimezone(UTC),
        ends_at=slot.end.astimezone(UTC),
        price_amount=Decimal(str(offered.cost)),
        price_currency=offered.currency,
        service_version=offered.version,
        status=BookingStatus.HELD.value,
        held_until=confirmation_deadline(datetime.now(UTC), slot.start),
        payment=_payment(data, offered),
    )


def _payment(data: BookingCreate, offered: OfferedService) -> BookingPayment:
    """One charge, later, when the admin confirms. ``on_site`` pays the fee only."""
    service_amount = money(Decimal(str(offered.cost)))
    fee = user_fee(service_amount, settings.platform_fee_rate, settings.platform_fee_floor)
    on_site = data.payment_type == PaymentType.ON_SITE
    return BookingPayment(
        payment_type=data.payment_type.value,
        service_amount=service_amount,
        platform_fee_amount=fee,
        total_amount=fee if on_site else money(service_amount + fee),
        payment_status="pending",
        remember_card=data.remember_card,
    )


def _to_filter(query: BookingQuery) -> BookingFilter:
    for bound in (query.starts_from, query.starts_to):
        if bound is not None and bound.tzinfo is None:
            raise ValidationError("from/to must include a timezone")
    if query.starts_from and query.starts_to and query.starts_from >= query.starts_to:
        raise ValidationError("'from' must be earlier than 'to'")
    return BookingFilter(
        organization_id=_optional_uuid(query.organization_id),
        customer_id=_optional_uuid(query.customer_id),
        personnel_id=_optional_uuid(query.personnel_id),
        statuses=tuple(s.value for s in query.statuses or ()),
        starts_from=query.starts_from,
        starts_to=query.starts_to,
    )


def _optional_uuid(value: str | None) -> uuid.UUID | None:
    return uuid.UUID(value) if value else None


def _to_domain(raw: BookingRecord) -> Booking:
    return Booking(
        **raw.to_api_dict(),
        confirm_until_msk=as_moscow(raw.held_until),
        currency=raw.price_currency,
    )
