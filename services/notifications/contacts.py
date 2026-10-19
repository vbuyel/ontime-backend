"""Contact lookups and channel selection for notification recipients."""
from __future__ import annotations

import uuid

from services.messaging.ports import Keyboard
from services.messaging.records import NO_CONTACT, ContactRecord
from services.messaging.repository import AbstractMessagingRepository

from .base import AbstractContactBook, AbstractCourier, AbstractMessageQueue
from .messages import Delivery, OutgoingEmail, OutgoingTelegram


class ContactBook(AbstractContactBook):
    """Channels of the people behind a booking. Without a directory nobody is reachable."""

    def __init__(self, messaging: AbstractMessagingRepository | None) -> None:
        self._messaging = messaging

    def customer(self, customer_id: str) -> ContactRecord:
        """Channels of the account behind a client profile; a walk-in client has none."""
        if self._messaging is None:
            return NO_CONTACT
        try:
            return self._messaging.customer_contact(uuid.UUID(customer_id))
        except ValueError:
            return NO_CONTACT

    def staff(self, organization_id: uuid.UUID, personnel_id: str) -> list[ContactRecord]:
        """The booking's master and every admin of the organization — one entry per user."""
        if self._messaging is None:
            return []
        return self._messaging.staff_contacts(organization_id, uuid.UUID(personnel_id))


class Courier(AbstractCourier):
    """Applies the recipient's preferences before queueing.

    Telegram needs a linked chat (linking is the opt-in) and a configured bot.
    """

    def __init__(self, queue: AbstractMessageQueue, telegram_configured: bool) -> None:
        self._queue = queue
        self._telegram_configured = telegram_configured

    def email(self, contact: ContactRecord, message: OutgoingEmail) -> bool:
        if not message.to_email or not contact.email_enabled:
            return False
        return self._queue.email(message)

    def telegram(
        self, contact: ContactRecord, delivery: Delivery, text: str, buttons: Keyboard = ()
    ) -> bool:
        if not self._telegram_configured or not contact.chat_id or not contact.telegram_enabled:
            return False
        message = OutgoingTelegram(
            kind=delivery.kind,
            organization_id=delivery.organization_id,
            booking_id=delivery.booking_id,
            dedupe_key=delivery.dedupe_key,
            chat_id=contact.chat_id,
            text=text,
            buttons=buttons,
        )
        return self._queue.telegram(message)
