"""Booking events -> messages to the client, the master and the admins.

Runs only in the worker (outbox relay) and is idempotent per ``event.id``: every
queued row carries a dedupe key derived from it.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from services.bookings.base import AbstractBookingService
from services.bookings.events import BOOKING_EVENTS
from services.bookings.models import Booking
from services.customers.base import AbstractCustomerService
from services.customers.models import Customer
from services.email.models import EmailTemplate
from services.exceptions import DomainError
from services.logging import get_logger
from services.messaging.records import ContactRecord
from services.shared.base_event_handler import EventHandlingService
from services.shared.events import DomainEvent

from . import text
from .base import AbstractBookingContext, AbstractContactBook, AbstractCourier, AbstractMessageQueue
from .messages import Delivery

log = get_logger(__name__)

EVENT_TEMPLATES: dict[str, EmailTemplate] = {
    "booking.held": EmailTemplate.BOOKING_HELD,
    "booking.confirmed": EmailTemplate.BOOKING_CONFIRMED,
    "booking.rescheduled": EmailTemplate.BOOKING_RESCHEDULED,
    "booking.cancelled": EmailTemplate.BOOKING_CANCELLED,
}


def dedupe(event: DomainEvent, suffix: str) -> str | None:
    """Idempotency key of one message caused by *event* (none for hand-built events)."""
    return f"{event.id}:{suffix}" if event.id else None


def event_organization(event: DomainEvent) -> uuid.UUID | None:
    raw = event.data.get("organization_id")
    return uuid.UUID(raw) if raw else None


@dataclass(frozen=True)
class Occasion:
    """One booking event with everything its messages need."""

    event: DomainEvent
    booking_id: uuid.UUID
    booking: Booking
    customer: Customer
    context: dict[str, str]

    def delivery(self, suffix: str) -> Delivery:
        return Delivery(
            kind=self.event.name,
            organization_id=event_organization(self.event),
            booking_id=self.booking_id,
            dedupe_key=dedupe(self.event, suffix),
        )


class BookingNotifier(EventHandlingService):
    events = BOOKING_EVENTS

    def __init__(
        self,
        queue: AbstractMessageQueue,
        bookings: AbstractBookingService,
        customers: AbstractCustomerService,
        contacts: AbstractContactBook,
        context: AbstractBookingContext,
        courier: AbstractCourier,
    ) -> None:
        self._queue = queue
        self._bookings = bookings
        self._customers = customers
        self._contacts = contacts
        self._context = context
        self._courier = courier

    def handle(self, event: DomainEvent) -> None:
        booking_id = uuid.UUID(event.data["booking_id"])
        organization_id = event_organization(event)
        self._queue.record(event.name, organization_id, booking_id, dedupe(event, "internal"))
        template = EVENT_TEMPLATES.get(event.name)
        if template is None:
            return
        occasion = self._occasion(event, booking_id)
        if occasion is not None:
            contact = self._notify_customer(occasion, template)
            self._notify_staff(occasion, skip_user_id=contact.user_id)

    def _occasion(self, event: DomainEvent, booking_id: uuid.UUID) -> Occasion | None:
        try:
            booking = self._bookings.get(str(booking_id))
            customer = self._customers.get(booking.customer_id)
        except DomainError as exc:
            # Permanent: the booking / client is gone — retrying cannot help.
            log.info("notification.skip_fanout", booking_id=str(booking_id), reason=str(exc))
            return None
        context = self._context.build(booking, customer)
        return Occasion(event, booking_id, booking, customer, context)

    def _notify_customer(self, occasion: Occasion, template: EmailTemplate) -> ContactRecord:
        customer = occasion.customer
        contact = self._contacts.customer(customer.id)
        if not customer.email:
            log.info("notification.skip_email_no_recipient", booking_id=str(occasion.booking_id))
        # The e-mail dedupe key keeps its historical shape (no user id).
        email = occasion.delivery("email").email(customer.email or "", template, occasion.context)
        self._courier.email(contact, email)
        message = text.customer_text(occasion.event.name, occasion.context)
        self._courier.telegram(contact, occasion.delivery(f"telegram:{contact.user_id}"), message)
        return contact

    def _notify_staff(self, occasion: Occasion, *, skip_user_id: str | None) -> None:
        """The master and the admins (a solo owner is both: one entry per user)."""
        organization_id = event_organization(occasion.event)
        if organization_id is None:
            return
        subject, body = text.staff_message(occasion.event.name, occasion.context)
        for staff in self._contacts.staff(organization_id, occasion.booking.personnel_id):
            if staff.user_id != skip_user_id:  # never notify the client twice
                self._notify_staff_member(occasion, staff, subject, body)

    def _notify_staff_member(
        self, occasion: Occasion, staff: ContactRecord, subject: str, body: str
    ) -> None:
        context = {"subject": subject, "message": body}
        delivery = occasion.delivery(f"email:{staff.user_id}")
        self._courier.email(staff, delivery.email(staff.email or "", EmailTemplate.NOTICE, context))
        self._courier.telegram(staff, occasion.delivery(f"telegram:{staff.user_id}"), body)
