"""Transports the dispatcher delivers queued messages through."""
from __future__ import annotations

from services.email.base import AbstractEmailService
from services.email.models import EmailTemplate
from services.messaging.ports import TelegramApi, keyboard_from_json
from services.messaging.repository import AbstractMessagingRepository
from services.messaging.telegram import TelegramSendError
from services.shared.retry import PermanentDeliveryError

from .base import NotificationChannel
from .records import QueuedMessageRecord


class EmailDeliveryError(Exception):
    """The mail transport refused or could not deliver a message."""


class EmailChannel(NotificationChannel):
    name = "email"

    def __init__(self, email: AbstractEmailService) -> None:
        self._email = email

    def send(self, row: QueuedMessageRecord) -> None:
        assert row.template is not None and row.recipient is not None
        sent = self._email.send_templated(EmailTemplate(row.template), row.recipient, row.payload)
        if not sent:
            raise EmailDeliveryError("mail transport rejected the message")


class TelegramChannel(NotificationChannel):
    name = "telegram"

    def __init__(self, api: TelegramApi, messaging: AbstractMessagingRepository | None) -> None:
        self._api = api
        self._messaging = messaging

    def send(self, row: QueuedMessageRecord) -> None:
        chat_id = int(str(row.recipient))
        try:
            buttons = keyboard_from_json(row.payload.get("buttons"))
            self._api.send_message(chat_id, str(row.payload["text"]), buttons or None)
        except TelegramSendError as exc:
            if not exc.permanent:
                raise
            # The user blocked or deleted the bot: stop messaging them and don't retry.
            if self._messaging is not None:
                self._messaging.unlink_chat(chat_id)
            raise PermanentDeliveryError(str(exc)) from None
