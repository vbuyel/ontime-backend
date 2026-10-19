"""The buttons under a reminder, and what pressing them does (``rem:`` callbacks)."""
from __future__ import annotations

import uuid

from core.config import settings
from services.bookings.attendance import AbstractAttendanceRepository
from services.bookings.base import AbstractBookingService
from services.bookings.models import ACTIVE_STATUSES, Booking, CancelledBy
from services.customers.base import AbstractCustomerService
from services.exceptions import NotFoundError
from services.messaging.callbacks_base import CallbackAction, CallbackHandler, CallbackReply
from services.messaging.ports import Button, Keyboard
from services.messaging.repository import AbstractMessagingRepository

from . import text
from .base import AbstractBookingContext

PREFIX = "rem"
CONFIRM, ASK_CANCEL, CANCEL = "ok", "no", "cx"


def _data(verb: str, booking_id: str) -> str:
    return f"{PREFIX}:{verb}:{booking_id}"


def reminder_keyboard(booking_id: str) -> Keyboard:
    """«Приду» / «Отменить» (+ a link to the visit when the frontend is on https)."""
    rows: list[list[Button]] = [
        [
            Button("Приду ✅", data=_data(CONFIRM, booking_id)),
            Button("Отменить ❌", data=_data(ASK_CANCEL, booking_id)),
        ]
    ]
    frontend = settings.frontend_url.rstrip("/")
    # Telegram refuses a url button that points at localhost or plain http.
    if frontend.startswith("https://"):
        rows.append([Button("Перенести 🔁", url=f"{frontend}/visits/{booking_id}")])
    return rows


class ReminderReplies(CallbackHandler):
    """The client's answer to a reminder. Only the owner of the booking may answer."""

    prefix = PREFIX

    def __init__(
        self,
        bookings: AbstractBookingService,
        customers: AbstractCustomerService,
        attendance: AbstractAttendanceRepository,
        messaging: AbstractMessagingRepository,
        context: AbstractBookingContext,
    ) -> None:
        self._bookings = bookings
        self._customers = customers
        self._attendance = attendance
        self._messaging = messaging
        self._context = context

    def handle(self, action: CallbackAction) -> CallbackReply:
        verb, _, booking_id = action.payload.partition(":")
        booking = self._own_booking(action.user_id, booking_id)
        if booking.status not in ACTIVE_STATUSES:
            return CallbackReply(toast=text.REPLY_INACTIVE, text=text.REPLY_INACTIVE)
        if verb == CONFIRM:
            return self._confirm(booking)
        if verb == ASK_CANCEL:
            return self._ask_cancel(booking)
        if verb == CANCEL:
            return self._cancel(booking)
        return CallbackReply(toast=text.REPLY_STALE)

    def _own_booking(self, user_id: uuid.UUID, booking_id: str) -> Booking:
        booking = self._bookings.get(booking_id)
        customer = self._messaging.customer_for_user(user_id)
        if customer is None or str(customer) != booking.customer_id:
            raise NotFoundError("Booking not found")
        return booking

    def _summary(self, booking: Booking) -> dict[str, str]:
        return self._context.build(booking, self._customers.get(booking.customer_id))

    def _confirm(self, booking: Booking) -> CallbackReply:
        self._attendance.confirm(uuid.UUID(booking.id))
        body = text.visit_summary(text.REPLY_CONFIRMED, self._summary(booking))
        cancel = Button("Отменить запись", data=_data(ASK_CANCEL, booking.id))
        return CallbackReply(toast=text.REPLY_CONFIRMED, text=body, buttons=[[cancel]])

    def _ask_cancel(self, booking: Booking) -> CallbackReply:
        body = text.visit_summary(text.REPLY_ASK_CANCEL, self._summary(booking))
        buttons = [
            [Button("Да, отменить", data=_data(CANCEL, booking.id))],
            [Button("Нет, приду", data=_data(CONFIRM, booking.id))],
        ]
        return CallbackReply(text=body, buttons=buttons)

    def _cancel(self, booking: Booking) -> CallbackReply:
        self._bookings.cancel(booking.id, CancelledBy.CUSTOMER)
        body = text.visit_summary(text.REPLY_CANCELLED, self._summary(booking))
        return CallbackReply(toast=text.REPLY_CANCELLED, text=body)
