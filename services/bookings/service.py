"""Booking domain service."""
from __future__ import annotations

import contextlib
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from services.availability.models import Slot
from services.catalog.service import CatalogService
from services.customers.service import CustomerService
from services.exceptions import (
    ConflictError,
    NotFoundError,
    SlotConflictError,
    ValidationError,
)
from services.logging import get_logger
from services.pagination import DEFAULT_LIMIT, Page
from services.personnel.service import PersonnelService
from services.shared.events import EventBus

from .models import Booking, BookingCreate, BookingStatus
from .protocols import BookingStore, SlotValidator

log = get_logger(__name__)


class BookingService:
    def __init__(
        self,
        catalog: CatalogService,
        customers: CustomerService,
        personnel: PersonnelService,
        events: EventBus,
        validate_slot: SlotValidator,
        store: BookingStore,
    ) -> None:
        self.catalog = catalog
        self.customers = customers
        self.personnel = personnel
        self.events = events
        self.validate_slot = validate_slot
        self._store = store

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def create(self, data: BookingCreate) -> Booking:
        # Read-phase: validate referenced entities exist.
        offered = self.catalog.get(data.service_id)
        self.customers.get(data.customer_id)
        resource = self.personnel.get(data.personnel_id)

        # Service and personnel must belong to the same org.
        if offered.organization_id != resource.organization_id:
            raise ValidationError(
                "Service and personnel belong to different organizations"
            )

        # Validate that the slot is free (pre-check for a user-friendly error;
        # the EXCLUDE constraint is the true ACID guarantee).
        slot = self.validate_slot(data.service_id, data.personnel_id, data.start)

        org_id = uuid.UUID(offered.organization_id)
        booking_id = uuid.uuid4()

        # ACID write: booking row + outbox event in one transaction.
        raw = self._store.add(
            booking_id=booking_id,
            organization_id=org_id,
            customer_id=uuid.UUID(data.customer_id),
            service_id=uuid.UUID(data.service_id),
            personnel_id=uuid.UUID(data.personnel_id),
            starts_at=data.start.astimezone(UTC),
            ends_at=slot.end.astimezone(UTC),
            price_amount=Decimal(str(offered.cost)),
            price_currency=offered.currency,
            service_version=offered.version,
            initial_status=BookingStatus.HELD,
        )

        log.info(
            "booking.created",
            booking_id=str(booking_id),
            organization_id=str(org_id),
            status=BookingStatus.HELD,
        )

        # Fire in-process event handlers AFTER the commit so handlers can
        # safely open their own transactions without nesting.
        self.events.publish(
            "booking.held",
            booking_id=str(booking_id),
            organization_id=str(org_id),
        )
        return self._to_domain(raw)

    def transition(self, booking_id: str, status: BookingStatus) -> Booking:
        allowed: dict[BookingStatus, set[str]] = {
            BookingStatus.CONFIRMED: {"held"},
            BookingStatus.CANCELLED: {"held", "confirmed"},
            BookingStatus.COMPLETED: {"confirmed"},
        }
        if status not in allowed:
            raise ValidationError(f"Unknown target status '{status}'")

        try:
            pk = uuid.UUID(booking_id)
        except ValueError:
            raise NotFoundError("Booking not found") from None

        # Atomic check-and-set with SELECT FOR UPDATE.
        raw = self._store.set_status(pk, status, allowed[status])

        log.info(
            "booking.transitioned",
            booking_id=booking_id,
            status=status,
            organization_id=str(raw["organization_id"]),
        )

        self.events.publish(
            f"booking.{status}",
            booking_id=booking_id,
            organization_id=str(raw["organization_id"]),
        )
        return self._to_domain(raw)

    def reschedule(self, booking_id: str, start: datetime) -> Booking:
        try:
            pk = uuid.UUID(booking_id)
        except ValueError:
            raise NotFoundError("Booking not found") from None

        raw = self._store.get(pk)
        if raw is None:
            raise NotFoundError("Booking not found") from None

        current_status = BookingStatus(raw["status"])
        if current_status not in {BookingStatus.HELD, BookingStatus.CONFIRMED}:
            raise ConflictError("Only active bookings can be rescheduled")

        # Validate new slot, excluding the current booking from the overlap check.
        new_slot = self._require_slot_for_reschedule(
            booking_id=pk,
            service_id=str(raw["service_id"]),
            personnel_id=str(raw["personnel_id"]),
            start=start,
        )

        updated = self._store.reschedule(
            booking_id=pk,
            new_starts_at=new_slot.start,
            new_ends_at=new_slot.end,
        )

        log.info(
            "booking.rescheduled",
            booking_id=booking_id,
            new_starts_at=new_slot.start.isoformat(),
            new_ends_at=new_slot.end.isoformat(),
            organization_id=str(raw["organization_id"]),
        )

        self.events.publish(
            "booking.rescheduled",
            booking_id=booking_id,
            organization_id=str(raw["organization_id"]),
        )
        return self._to_domain(updated)

    def get(self, booking_id: str) -> Booking:
        try:
            pk = uuid.UUID(booking_id)
        except ValueError:
            raise NotFoundError("Booking not found") from None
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
    ) -> Page[Booking]:
        org_uuid = uuid.UUID(organization_id) if organization_id else None
        items, next_cursor = self._store.list_all(
            organization_id=org_uuid,
            cursor=cursor,
            limit=limit,
            customer_id=uuid.UUID(customer_id) if customer_id else None,
            personnel_id=uuid.UUID(personnel_id) if personnel_id else None,
        )
        return Page(
            items=[self._to_domain(r) for r in items],
            next_cursor=next_cursor,
            limit=limit,
        )

    def is_occupied(
        self, resource_id: str, start: datetime, end: datetime
    ) -> bool:
        """Indexed SQL query — called by AvailabilityService as a callback."""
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
    ) -> dict[str, list[tuple[datetime, datetime]]]:
        """Batch-retrieves occupied booking windows for multiple personnel in 1 SQL query."""
        p_uuids = []
        for rid in resource_ids:
            with contextlib.suppress(ValueError):
                p_uuids.append(uuid.UUID(rid))
        if not p_uuids:
            return {}
        raw = self._store.get_occupied_intervals(p_uuids, start, end)
        return {str(pid): intervals for pid, intervals in raw.items()}

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _require_slot_for_reschedule(
        self,
        booking_id: uuid.UUID,
        service_id: str,
        personnel_id: str,
        start: datetime,
    ) -> Slot:
        """Validate a new slot, ignoring the booking being rescheduled."""
        if start.tzinfo is None:
            raise ValidationError("start must include a timezone") from None
        normalized = start.astimezone(UTC)

        offered = self.catalog.get(service_id)
        end = normalized + timedelta(minutes=offered.duration_minutes)

        # Check conflicts excluding the current booking.
        try:
            pid = uuid.UUID(personnel_id)
        except ValueError:
            raise NotFoundError("Personnel not found") from None

        occupied = self._store.is_occupied(pid, normalized, end, exclude_booking_id=booking_id)
        if occupied:
            raise SlotConflictError("Time slot is unavailable")

        return Slot(personnel_id=personnel_id, start=normalized, end=end)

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
        )
