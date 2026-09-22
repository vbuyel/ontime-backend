"""
Bookings service — owns the appointment lifecycle.

ACID design:
  - create()     → booking row + outbox event inserted in ONE transaction
                   (via BookingRepository.add); fires EventBus AFTER commit.
  - transition() → SELECT FOR UPDATE + UPDATE + outbox in ONE transaction
                   (via BookingRepository.set_status).
  - reschedule() → validates new slot excluding the current booking, then
                   atomically updates start/end + outbox.
  - is_occupied()→ indexed SQL query (O(log n)) replacing O(n) in-memory scan.
"""
from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from enum import StrEnum
from typing import Protocol

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from services.availability import Slot
from services.catalog import CatalogService
from services.customers import CustomerService
from services.exceptions import (
    NotFoundError,
    SlotConflictError,
    StateTransitionError,
)
from services.logging import get_logger
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page
from services.personnel import PersonnelService
from services.shared import EventBus

log = get_logger(__name__)


# ---------------------------------------------------------------------------
# Domain models
# ---------------------------------------------------------------------------


class BookingStatus(StrEnum):
    HELD = "held"
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"
    COMPLETED = "completed"


class BookingCreate(BaseModel):
    customer_id: str
    service_id: str
    personnel_id: str
    start: datetime


class Booking(BookingCreate):
    id: str
    organization_id: str
    end: datetime
    status: BookingStatus


SlotValidator = Callable[[str, str, datetime], Slot]


# ---------------------------------------------------------------------------
# Storage protocol (ISP — only what BookingService needs)
# ---------------------------------------------------------------------------


class BookingStore(Protocol):
    def add(
        self,
        booking_id: uuid.UUID,
        organization_id: uuid.UUID,
        customer_id: uuid.UUID,
        service_id: uuid.UUID,
        personnel_id: uuid.UUID,
        starts_at: datetime,
        ends_at: datetime,
        price_amount: Decimal,
        price_currency: str,
        service_version: int,
        initial_status: str,
    ) -> dict: ...

    def get(self, booking_id: uuid.UUID) -> dict | None: ...

    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]: ...

    def set_status(
        self,
        booking_id: uuid.UUID,
        new_status: str,
        allowed_from: set[str],
    ) -> dict: ...

    def reschedule(
        self,
        booking_id: uuid.UUID,
        new_starts_at: datetime,
        new_ends_at: datetime,
    ) -> dict: ...

    def is_occupied(
        self,
        personnel_id: uuid.UUID,
        starts_at: datetime,
        ends_at: datetime,
        exclude_booking_id: uuid.UUID | None,
    ) -> bool: ...


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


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
            raise HTTPException(
                422, "Service and personnel belong to different organizations"
            )

        # Validate that the slot is free (pre-check for a user-friendly error;
        # the EXCLUDE constraint is the true ACID guarantee).
        slot = self.validate_slot(data.service_id, data.personnel_id, data.start)

        org_id = uuid.UUID(offered.organization_id)
        booking_id = uuid.uuid4()

        # ACID write: booking row + outbox event in one transaction.
        try:
            raw = self._store.add(
                booking_id=booking_id,
                organization_id=org_id,
                customer_id=uuid.UUID(data.customer_id),
                service_id=uuid.UUID(data.service_id),
                personnel_id=uuid.UUID(data.personnel_id),
                starts_at=data.start.astimezone(timezone.utc),
                ends_at=slot.end.astimezone(timezone.utc),
                price_amount=Decimal(str(offered.cost)),
                price_currency=offered.currency,
                service_version=offered.version,
                initial_status=BookingStatus.HELD,
            )
        except SlotConflictError as exc:
            log.warn("booking.create_conflict", reason=str(exc))
            raise HTTPException(409, str(exc)) from exc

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
            raise HTTPException(422, f"Unknown target status '{status}'")

        try:
            pk = uuid.UUID(booking_id)
        except ValueError:
            raise HTTPException(404, "Booking not found")

        # Atomic check-and-set with SELECT FOR UPDATE.
        try:
            raw = self._store.set_status(pk, status, allowed[status])
        except NotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        except StateTransitionError as exc:
            log.warn("booking.transition_error", booking_id=booking_id, error=str(exc))
            raise HTTPException(409, str(exc)) from exc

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
            raise HTTPException(404, "Booking not found")

        raw = self._store.get(pk)
        if raw is None:
            raise HTTPException(404, "Booking not found")

        current_status = BookingStatus(raw["status"])
        if current_status not in {BookingStatus.HELD, BookingStatus.CONFIRMED}:
            raise HTTPException(409, "Only active bookings can be rescheduled")

        # Validate new slot, excluding the current booking from the overlap check.
        new_slot = self._require_slot_for_reschedule(
            booking_id=pk,
            service_id=str(raw["service_id"]),
            personnel_id=str(raw["personnel_id"]),
            start=start,
        )

        try:
            updated = self._store.reschedule(
                booking_id=pk,
                new_starts_at=new_slot.start,
                new_ends_at=new_slot.end,
            )
        except NotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc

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

    def list_all(
        self,
        organization_id: str | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> Page[Booking]:
        org_uuid = uuid.UUID(organization_id) if organization_id else None
        items, next_cursor = self._store.list_all(
            organization_id=org_uuid, cursor=cursor, limit=limit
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
            raise HTTPException(422, "start must include a timezone")
        normalized = start.astimezone(timezone.utc)

        offered = self.catalog.get(service_id)
        end = normalized + timedelta(minutes=offered.duration_minutes)

        # Check conflicts excluding the current booking.
        try:
            pid = uuid.UUID(personnel_id)
        except ValueError:
            raise HTTPException(404, "Personnel not found")

        occupied = self._store.is_occupied(pid, normalized, end, exclude_booking_id=booking_id)
        if occupied:
            raise HTTPException(409, "Time slot is unavailable")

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


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------


def build_router(service: BookingService) -> APIRouter:
    router = APIRouter(prefix="/bookings", tags=["bookings"])

    @router.post("", response_model=Booking, status_code=201)
    def create(data: BookingCreate) -> Booking:
        return service.create(data)

    @router.get("", response_model=Page[Booking])
    def list_all(
        organization_id: str | None = None,
        cursor: str | None = None,
        limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    ) -> Page[Booking]:
        return service.list_all(
            organization_id=organization_id, cursor=cursor, limit=limit
        )

    @router.post("/{booking_id}/status/{status}", response_model=Booking)
    def transition(booking_id: str, status: BookingStatus) -> Booking:
        return service.transition(booking_id, status)

    @router.post("/{booking_id}/reschedule", response_model=Booking)
    def reschedule(booking_id: str, start: datetime) -> Booking:
        return service.reschedule(booking_id, start)

    return router
