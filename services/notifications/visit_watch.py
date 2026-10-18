"""Visits whose client was reminded on Telegram but has not answered (worker job).

A client who ignores "Приду / Отменить" shortly before the visit is the likeliest no-show.
Staff get one alert per visit, so they can call the client or offer the slot to someone else.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from services.bookings.attendance import AbstractAttendanceRepository
from services.bookings.base import AbstractBookingService
from services.bookings.models import Booking
from services.customers.base import AbstractCustomerService
from services.customers.models import Customer
from services.email.models import EmailTemplate
from services.exceptions import DomainError
from services.logging import get_logger
from services.messaging.records import ContactRecord

from . import text
from .base import (
    AbstractBookingContext,
    AbstractContactBook,
    AbstractCourier,
    AbstractVisitWatch,
)
from .messages import Delivery
from .reminders import REMINDER_LABELS, reminder_delivery, telegram_key
from .repository import AbstractNotificationRepository

log = get_logger(__name__)

# Visits starting within this long are checked for an answer.
WATCH_AHEAD = timedelta(hours=3)
KIND = "booking.unconfirmed"


class VisitWatch(AbstractVisitWatch):
    def __init__(
        self,
        bookings: AbstractBookingService,
        customers: AbstractCustomerService,
        contacts: AbstractContactBook,
        context: AbstractBookingContext,
        courier: AbstractCourier,
        attendance: AbstractAttendanceRepository,
        notifications: AbstractNotificationRepository,
    ) -> None:
        self._bookings = bookings
        self._customers = customers
        self._contacts = contacts
        self._context = context
        self._courier = courier
        self._attendance = attendance
        self._notifications = notifications

    def flag_unconfirmed(self, now: datetime | None = None) -> int:
        now = now or datetime.now(UTC)
        due = self._bookings.list_confirmed_starting_between(now, now + WATCH_AHEAD)
        flagged = sum(self._flag(booking) for booking in due)
        if flagged:
            log.info("visits.unconfirmed_flagged", count=flagged)
        return flagged

    def _flag(self, booking: Booking) -> int:
        if self._attendance.is_confirmed(uuid.UUID(booking.id)):
            return 0
        try:
            customer = self._customers.get(booking.customer_id)
        except DomainError:
            return 0
        contact = self._contacts.customer(customer.id)
        if not self._was_reminded(booking, contact):
            return 0
        return int(self._alert_staff(booking, customer, contact) > 0)

    def _was_reminded(self, booking: Booking, contact: ContactRecord) -> bool:
        """Only a client who could answer (a Telegram reminder went out) is "unconfirmed"."""
        if not (contact.chat_id and contact.telegram_enabled):
            return False
        keys = (
            telegram_key(reminder_delivery(booking, REMINDER_LABELS[lead]))
            for lead in contact.reminder_leads
        )
        return any(self._notifications.exists_dedupe_key(key) for key in keys)

    def _alert_staff(self, booking: Booking, customer: Customer, contact: ContactRecord) -> int:
        subject, body = text.unconfirmed_message(self._context.build(booking, customer))
        organization = uuid.UUID(booking.organization_id)
        staff = self._contacts.staff(organization, booking.personnel_id)
        return sum(
            self._alert(booking, member, subject, body)
            for member in staff
            if member.user_id != contact.user_id
        )

    def _alert(self, booking: Booking, staff: ContactRecord, subject: str, body: str) -> int:
        stamp = int(booking.start.timestamp())

        def delivery(channel: str) -> Delivery:
            return Delivery(
                kind=KIND,
                organization_id=uuid.UUID(booking.organization_id),
                booking_id=uuid.UUID(booking.id),
                dedupe_key=f"unconfirmed:{booking.id}:{stamp}:{channel}:{staff.user_id}",
            )

        notice = {"subject": subject, "message": body}
        email = delivery("email").email(staff.email or "", EmailTemplate.NOTICE, notice)
        sent = int(self._courier.email(staff, email))
        return sent + int(self._courier.telegram(staff, delivery("telegram"), body))
