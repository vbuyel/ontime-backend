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
from .replies import reminder_keyboard

log = get_logger(__name__)

# Reminders a client may ask for: minutes before the start -> label. The label is part of the
# dedupe key (``24h`` keeps the key it always had). A client's own choice (``reminder_leads``
# of their contact) decides which of these they get; the default is the 24 h one (A.6).
REMINDER_LABELS: dict[int, str] = {4320: "3d", 1440: "24h", 720: "12h", 180: "3h", 60: "1h"}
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
        queued = sum(self._queue_lead(minutes, now) for minutes in REMINDER_LABELS)
        if queued:
            log.info("notification.reminders_queued", count=queued)
        return queued

    def _queue_lead(self, minutes: int, now: datetime) -> int:
        lead = timedelta(minutes=minutes)
        after = max(now, now + lead - REMINDER_CATCH_UP)
        due = self._bookings.list_confirmed_starting_between(after, now + lead)
        return sum(self._queue_reminder(booking, minutes) for booking in due)

    def _queue_reminder(self, booking: Booking, minutes: int) -> int:
        try:
            customer = self._customers.get(booking.customer_id)
        except DomainError:
            return 0
        contact = self._contacts.customer(customer.id)
        if minutes not in contact.reminder_leads:
            return 0
        delivery = reminder_delivery(booking, REMINDER_LABELS[minutes])
        context = self._context.build(booking, customer)
        email = delivery.email(customer.email or "", EmailTemplate.BOOKING_REMINDER, context)
        telegram = dataclasses.replace(delivery, dedupe_key=telegram_key(delivery))
        message = text.customer_text(delivery.kind, context)
        queued = int(self._courier.email(contact, email))
        buttons = reminder_keyboard(booking.id)
        return queued + int(self._courier.telegram(contact, telegram, message, buttons))


def reminder_delivery(booking: Booking, label: str) -> Delivery:
    return Delivery(
        kind=f"{text.REMINDER_PREFIX}{label}",
        organization_id=uuid.UUID(booking.organization_id),
        booking_id=uuid.UUID(booking.id),
        dedupe_key=f"reminder:{booking.id}:{label}:{int(booking.start.timestamp())}",
    )


def telegram_key(delivery: Delivery) -> str:
    """The dedupe key of the Telegram copy of a reminder."""
    return f"{delivery.dedupe_key}:telegram"
