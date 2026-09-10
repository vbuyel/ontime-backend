from collections.abc import Callable
from datetime import datetime
from enum import StrEnum
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.services import personnel
from backend.services.availability import Slot
from backend.services.catalog import CatalogService
from backend.services.customers import CustomerService
from backend.services.personnel import PersonnelService
from backend.services.shared import EventBus, require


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
    end: datetime
    status: BookingStatus


SlotValidator = Callable[[str, str, datetime], Slot]


class BookingService:
    def __init__(
        self,
        catalog: CatalogService,
        customers: CustomerService,
        personnel: PersonnelService,
        events: EventBus,
        validate_slot: SlotValidator,
    ) -> None:
        self.catalog = catalog
        self.customers = customers
        self.personnel = personnel
        self.events = events
        self.validate_slot = validate_slot
        self.items: dict[str, Booking] = {}

    def create(self, data: BookingCreate) -> Booking:
        customer = self.customers.get(data.customer_id)
        offered = self.catalog.get(data.service_id)
        resource = self.personnel.get(data.resource_id)
        organization_ids = {
            customer.organization_id,
            offered.organization_id,
            resource.organization_id,
        }
        if len(organization_ids) != 1:
            raise HTTPException(422, "Booking entities belong to different organizations")
        slot = self.validate_slot(data.service_id, data.resource_id, data.start)
        booking = Booking(
            id=str(uuid4()),
            end=slot.end,
            status=BookingStatus.HELD,
            **data.model_dump(),
        )
        self.items[booking.id] = booking
        self.events.publish("booking.held", booking_id=booking.id)
        return booking

    def transition(self, booking_id: str, status: BookingStatus) -> Booking:
        booking = require(self.items, booking_id, "Booking")
        allowed = {
            BookingStatus.CONFIRMED: {BookingStatus.HELD},
            BookingStatus.CANCELLED: {
                BookingStatus.HELD,
                BookingStatus.CONFIRMED,
            },
            BookingStatus.COMPLETED: {BookingStatus.CONFIRMED},
        }
        if booking.status not in allowed.get(status, set()):
            raise HTTPException(409, f"Cannot change {booking.status} to {status}")
        booking.status = status
        self.events.publish(f"booking.{status}", booking_id=booking.id)
        return booking

    def reschedule(self, booking_id: str, start: datetime) -> Booking:
        booking = require(self.items, booking_id, "Booking")
        if booking.status not in {BookingStatus.HELD, BookingStatus.CONFIRMED}:
            raise HTTPException(409, "Only active bookings can be rescheduled")
        old_status = booking.status
        booking.status = BookingStatus.CANCELLED
        try:
            slot = self.validate_slot(booking.service_id, booking.resource_id, start)
        finally:
            booking.status = old_status
        booking.start, booking.end = start, slot.end
        self.events.publish("booking.rescheduled", booking_id=booking.id)
        return booking

    def is_occupied(self, resource_id: str, start: datetime, end: datetime) -> bool:
        return any(
            item.resource_id == resource_id
            and item.status in {BookingStatus.HELD, BookingStatus.CONFIRMED}
            and item.start < end
            and start < item.end
            for item in self.items.values()
        )


def build_router(service: BookingService) -> APIRouter:
    router = APIRouter(prefix="/bookings", tags=["bookings"])

    @router.post("", response_model=Booking, status_code=201)
    def create(data: BookingCreate) -> Booking:
        return service.create(data)

    @router.get("", response_model=list[Booking])
    def list_all() -> list[Booking]:
        return list(service.items.values())

    @router.post("/{booking_id}/status/{status}", response_model=Booking)
    def transition(booking_id: str, status: BookingStatus) -> Booking:
        return service.transition(booking_id, status)

    @router.post("/{booking_id}/reschedule", response_model=Booking)
    def reschedule(booking_id: str, start: datetime) -> Booking:
        return service.reschedule(booking_id, start)

    return router
