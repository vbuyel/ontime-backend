"""Booking domain service."""
from __future__ import annotations

import contextlib
import uuid
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from core.config import settings
from services.catalog.service import CatalogService
from services.customers.service import CustomerService
from services.exceptions import (
    ConflictError,
    NotFoundError,
    ValidationError,
)
from services.logging import get_logger
from services.pagination import DEFAULT_LIMIT, Page
from services.payments.money import money, user_fee
from services.personnel.service import PersonnelService

from .models import (
    ACTIVE_STATUSES,
    ALLOWED_TRANSITIONS,
    STARTED_ONLY,
    Booking,
    BookingCreate,
    BookingStatus,
    CancelledBy,
    PaymentType,
)
from .protocols import BookingStore, SlotValidator

log = get_logger(__name__)

BookingGate = Callable[[uuid.UUID, str], None]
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


class BookingService:
    def __init__(
        self,
        catalog: CatalogService,
        customers: CustomerService,
        personnel: PersonnelService,
        validate_slot: SlotValidator,
        store: BookingStore,
    ) -> None:
        self.catalog = catalog
        self.customers = customers
        self.personnel = personnel
        self.validate_slot = validate_slot
        self._store = store
        self._gate: BookingGate | None = None

    def set_gate(self, gate: BookingGate) -> None:
        """Late-bound policy (billing restrictions, online payments): ``gate(org_id, payment_type)``.

        Raises to veto the booking. Wired in the composition root because the billing and
        payment services themselves depend on this one.
        """
        self._gate = gate

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def create(self, data: BookingCreate) -> Booking:
        # Read-phase: validate referenced entities exist.
        offered = self.catalog.get(data.service_id)
        self.customers.get(data.customer_id)
        resource = self.personnel.get(data.personnel_id)

        if not offered.active:
            raise ValidationError("Service is not active")

        # Service and personnel must belong to the same org.
        if offered.organization_id != resource.organization_id:
            raise ValidationError(
                "Service and personnel belong to different organizations"
            )

        # Validate that the slot is free, in the future and within working hours
        # (pre-check for a user-friendly error; the EXCLUDE constraint is the true
        # ACID guarantee).
        slot = self.validate_slot(data.service_id, data.personnel_id, data.start)

        org_id = uuid.UUID(offered.organization_id)
        booking_id = uuid.uuid4()

        if self._gate is not None:
            self._gate(org_id, data.payment_type.value)
        service_amount = money(Decimal(str(offered.cost)))
        fee = user_fee(service_amount, settings.platform_fee_rate, settings.platform_fee_floor)
        # One charge, later, when the admin confirms. on_site pays the fee only.
        charged = fee if data.payment_type == PaymentType.ON_SITE else money(service_amount + fee)

        # ACID write: booking row + outbox event in one transaction. A hold whose
        # confirmation window already ended is cancelled inside that transaction.
        raw = self._store.add(
            booking_id=booking_id,
            organization_id=org_id,
            customer_id=uuid.UUID(data.customer_id),
            service_id=uuid.UUID(data.service_id),
            personnel_id=uuid.UUID(data.personnel_id),
            starts_at=slot.start.astimezone(UTC),
            ends_at=slot.end.astimezone(UTC),
            price_amount=Decimal(str(offered.cost)),
            price_currency=offered.currency,
            service_version=offered.version,
            initial_status=BookingStatus.HELD,
            held_until=confirmation_deadline(datetime.now(UTC), slot.start),
            payment={
                "payment_type": data.payment_type.value,
                "service_amount": service_amount,
                "platform_fee_amount": fee,
                "total_amount": charged,
                "payment_status": "pending",
                "remember_card": data.remember_card,
            },
        )

        log.info(
            "booking.created",
            booking_id=str(booking_id),
            organization_id=str(org_id),
            status=BookingStatus.HELD,
        )

        # No in-process publish: the ``booking.held`` event is already in the outbox
        # (same transaction) and is delivered by the relay worker.
        return self._to_domain(raw)

    def transition(
        self,
        booking_id: str,
        status: BookingStatus,
        cancelled_by: CancelledBy | None = None,
        reason: str | None = None,
    ) -> Booking:
        allowed = ALLOWED_TRANSITIONS.get(status)
        if allowed is None:
            raise ValidationError(f"Unknown target status '{status}'")

        pk = self._parse_id(booking_id)

        is_cancel = status == BookingStatus.CANCELLED

        # Atomic check-and-set with SELECT FOR UPDATE.
        raw = self._store.set_status(
            pk,
            status,
            {s.value for s in allowed},
            require_started=status in STARTED_ONLY,
            cancelled_by=(cancelled_by or CancelledBy.BUSINESS).value if is_cancel else None,
            cancellation_reason=reason if is_cancel else None,
        )

        log.info(
            "booking.transitioned",
            booking_id=booking_id,
            status=status,
            organization_id=str(raw["organization_id"]),
        )

        return self._to_domain(raw)

    def cancel(
        self,
        booking_id: str,
        cancelled_by: CancelledBy,
        reason: str | None = None,
    ) -> Booking:
        """Cancel (never delete) a booking; the slot is freed and ``booking.cancelled`` fires."""
        return self.transition(
            booking_id, BookingStatus.CANCELLED, cancelled_by=cancelled_by, reason=reason
        )

    def reschedule(self, booking_id: str, start: datetime) -> Booking:
        pk = self._parse_id(booking_id)

        raw = self._store.get(pk)
        if raw is None:
            raise NotFoundError("Booking not found") from None

        current_status = BookingStatus(raw["status"])
        if current_status not in ACTIVE_STATUSES:
            raise ConflictError("Only active bookings can be rescheduled")

        # Same rules as creation (past, active service, working hours, days off,
        # overlaps) — the booking being moved is excluded from the overlap check.
        new_slot = self.validate_slot(
            str(raw["service_id"]),
            str(raw["personnel_id"]),
            start,
            exclude_booking_id=booking_id,
        )

        new_deadline = (
            confirmation_deadline(datetime.now(UTC), new_slot.start)
            if current_status == BookingStatus.HELD
            else None
        )
        updated = self._store.reschedule(
            booking_id=pk,
            new_starts_at=new_slot.start.astimezone(UTC),
            new_ends_at=new_slot.end.astimezone(UTC),
            held_until=new_deadline,
        )

        log.info(
            "booking.rescheduled",
            booking_id=booking_id,
            new_starts_at=new_slot.start.isoformat(),
            new_ends_at=new_slot.end.isoformat(),
            organization_id=str(raw["organization_id"]),
        )

        return self._to_domain(updated)

    # ------------------------------------------------------------------
    # Background jobs (called by the worker)
    # ------------------------------------------------------------------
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
            for raw in rows:
                yield self._to_domain(raw)
            if len(rows) < batch_size:
                return
            last = rows[-1]
            cursor = (last["start"], last["id"])

    def get(self, booking_id: str) -> Booking:
        pk = self._parse_id(booking_id)
        raw = self._store.get(pk)
        if raw is None:
            raise NotFoundError("Booking not found") from None
        return self._to_domain(raw)

    def list_all(
        self,
        organization_id: str | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
        customer_id: str | None = None,
        personnel_id: str | None = None,
        statuses: Sequence[BookingStatus] | None = None,
        starts_from: datetime | None = None,
        starts_to: datetime | None = None,
    ) -> Page[Booking]:
        """Bookings in calendar order (by start time). ``starts_from`` inclusive, ``starts_to`` exclusive."""
        for bound in (starts_from, starts_to):
            if bound is not None and bound.tzinfo is None:
                raise ValidationError("from/to must include a timezone")
        if starts_from and starts_to and starts_from >= starts_to:
            raise ValidationError("'from' must be earlier than 'to'")
        org_uuid = uuid.UUID(organization_id) if organization_id else None
        items, next_cursor = self._store.list_all(
            organization_id=org_uuid,
            cursor=cursor,
            limit=limit,
            customer_id=uuid.UUID(customer_id) if customer_id else None,
            personnel_id=uuid.UUID(personnel_id) if personnel_id else None,
            statuses=[s.value for s in statuses] if statuses else None,
            starts_from=starts_from,
            starts_to=starts_to,
        )
        return Page(
            items=[self._to_domain(r) for r in items],
            next_cursor=next_cursor,
            limit=limit,
        )

    def is_occupied(
        self, resource_id: str, start: datetime, end: datetime
    ) -> bool:
        """Indexed SQL query: does a live booking overlap the window?"""
        try:
            pid = uuid.UUID(resource_id)
        except ValueError:
            return False
        return self._store.is_occupied(pid, start, end, exclude_booking_id=None)

    def get_occupied_intervals(
        self,
        resource_ids: list[str],
        start: datetime,
        end: datetime,
        exclude_booking_id: str | None = None,
    ) -> dict[str, list[tuple[datetime, datetime]]]:
        """Batch-retrieves occupied booking windows for multiple personnel in 1 SQL query."""
        p_uuids = []
        for rid in resource_ids:
            with contextlib.suppress(ValueError):
                p_uuids.append(uuid.UUID(rid))
        if not p_uuids:
            return {}
        exclude = uuid.UUID(exclude_booking_id) if exclude_booking_id else None
        raw = self._store.get_occupied_intervals(p_uuids, start, end, exclude)
        return {str(pid): intervals for pid, intervals in raw.items()}

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_id(booking_id: str) -> uuid.UUID:
        try:
            return uuid.UUID(booking_id)
        except ValueError:
            raise NotFoundError("Booking not found") from None

    @staticmethod
    def _to_domain(raw: dict) -> Booking:
        return Booking(
            id=str(raw["id"]),
            organization_id=str(raw["organization_id"]),
            customer_id=str(raw["customer_id"]),
            service_id=str(raw["service_id"]),
            personnel_id=str(raw["personnel_id"]),
            start=raw["start"],
            end=raw["end"],
            status=BookingStatus(raw["status"]),
            held_until=raw.get("held_until"),
            confirm_until_msk=as_moscow(raw.get("held_until")),
            cancelled_at=raw.get("cancelled_at"),
            cancelled_by=raw.get("cancelled_by"),
            cancellation_reason=raw.get("cancellation_reason"),
            payment_type=raw.get("payment_type", PaymentType.ON_SITE),
            remember_card=raw.get("remember_card", False),
            service_amount=raw.get("service_amount"),
            platform_fee_amount=raw.get("platform_fee_amount"),
            total_amount=raw.get("total_amount"),
            currency=raw["price_currency"],
            payment_status=raw.get("payment_status", "not_required"),
        )
