"""Reminders before a confirmed visit (worker job)."""
from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, datetime, timedelta

from services.bookings.base import AbstractBookingService
from services.bookings.models import Booking
from services.customers.base import AbstractCustomerService
from services.email.models import EmailTemplate
from services.exceptions import DomainError
from services.logging import get_logger

from . import text
from .base import (
    AbstractBookingContext,
    AbstractContactBook,
    AbstractCourier,
    AbstractReminderScheduler,
)
from .messages import Delivery

log = get_logger(__name__)

# Reminders go out this long before the start (label -> lead time). Decision A.6: 24h only.
# Add e.g. ("2h", timedelta(hours=2)) to send a second one.
REMINDER_LEADS: tuple[tuple[str, timedelta], ...] = (("24h", timedelta(hours=24)),)
# A reminder is sent once the start is within `lead`, but only while that moment is
# recent: a booking made 3 hours before it starts never gets a "24h" reminder. This
# window is also how long the worker may be down without losing reminders.
REMINDER_CATCH_UP = timedelta(minutes=30)


class ReminderScheduler(AbstractReminderScheduler):
    """Idempotent: the dedupe key is ``booking + lead + start time``, so a re-scan never
    double-sends while a rescheduled booking is reminded again."""

    def __init__(
        self,
        bookings: AbstractBookingService,
        customers: AbstractCustomerService,
        contacts: AbstractContactBook,
        context: AbstractBookingContext,
        courier: AbstractCourier,
    ) -> None:
        self._bookings = bookings
        self._customers = customers
        self._contacts = contacts
        self._context = context
        self._courier = courier

    def queue_reminders(self, now: datetime | None = None) -> int:
        now = now or datetime.now(UTC)
        queued = sum(self._queue_lead(label, lead, now) for label, lead in REMINDER_LEADS)
        if queued:
            log.info("notification.reminders_queued", count=queued)
        return queued

    def _queue_lead(self, label: str, lead: timedelta, now: datetime) -> int:
        after = max(now, now + lead - REMINDER_CATCH_UP)
        due = self._bookings.list_confirmed_starting_between(after, now + lead)
        return sum(self._queue_reminder(booking, label) for booking in due)

    def _queue_reminder(self, booking: Booking, label: str) -> int:
        try:
            customer = self._customers.get(booking.customer_id)
        except DomainError:
            return 0
        delivery = _reminder_delivery(booking, label)
        context = self._context.build(booking, customer)
        contact = self._contacts.customer(customer.id)
        email = delivery.email(customer.email or "", EmailTemplate.BOOKING_REMINDER, context)
        telegram = dataclasses.replace(delivery, dedupe_key=f"{delivery.dedupe_key}:telegram")
        message = text.customer_text(delivery.kind, context)
        queued = int(self._courier.email(contact, email))
        return queued + int(self._courier.telegram(contact, telegram, message))


def _reminder_delivery(booking: Booking, label: str) -> Delivery:
    return Delivery(
        kind=f"{text.REMINDER_PREFIX}{label}",
        organization_id=uuid.UUID(booking.organization_id),
        booking_id=uuid.UUID(booking.id),
        dedupe_key=f"reminder:{booking.id}:{label}:{int(booking.start.timestamp())}",
    )
