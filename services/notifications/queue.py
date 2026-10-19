"""The message queue: rows in ``notifications`` that the worker delivers later."""
from __future__ import annotations

import uuid
from typing import Any

from services.email.models import EmailTemplate
from services.messaging.ports import keyboard_to_json

from .base import AbstractMessageQueue
from .messages import Delivery, Notice, OutgoingEmail, OutgoingTelegram
from .records import NewNotification
from .repository import AbstractNotificationRepository


class MessageQueue(AbstractMessageQueue):
    def __init__(self, store: AbstractNotificationRepository) -> None:
        self._store = store

    def email(self, message: OutgoingEmail) -> bool:
        return self._add(
            message,
            channel="email",
            recipient=message.to_email,
            template=message.template.value,
            payload=message.context,
        )

    def telegram(self, message: OutgoingTelegram) -> bool:
        payload: dict[str, Any] = {"text": message.text}
        if message.buttons:
            payload["buttons"] = keyboard_to_json(message.buttons)
        return self._add(
            message, channel="telegram", recipient=str(message.chat_id), payload=payload
        )

    def record(self, kind: str, organization_id: uuid.UUID | None, booking_id: uuid.UUID,
               dedupe_key: str | None) -> bool:
        delivery = Delivery(
            kind=kind,
            organization_id=organization_id,
            booking_id=booking_id,
            dedupe_key=dedupe_key,
        )
        return self._add(delivery, channel="internal", status="sent")

    def notice(self, notice: Notice) -> bool:
        return self.email(
            OutgoingEmail(
                kind="notice",
                to_email=notice.to_email,
                template=EmailTemplate.NOTICE,
                context={"subject": notice.subject, "message": notice.message},
                organization_id=notice.organization_id,
                booking_id=notice.booking_id,
                dedupe_key=notice.dedupe_key,
            )
        )

    def password_reset(self, to_email: str, reset_link: str, expiry_minutes: int) -> None:
        context = {"reset_link": reset_link, "expiry_minutes": expiry_minutes}
        self._one_time("auth.password_reset", to_email, EmailTemplate.PASSWORD_RESET, context)

    def email_change(self, to_email: str, confirm_link: str, expiry_hours: int) -> None:
        context = {"confirm_link": confirm_link, "expiry_hours": expiry_hours}
        self._one_time("auth.email_change", to_email, EmailTemplate.EMAIL_CHANGE, context)

    def invitation(self, to_email: str, accept_link: str, expiry_hours: int,
                   organization_id: uuid.UUID | None = None) -> None:
        context = {"accept_link": accept_link, "expiry_hours": expiry_hours}
        self._one_time(
            "auth.invitation", to_email, EmailTemplate.INVITATION, context, organization_id
        )

    def _one_time(self, kind: str, to_email: str, template: EmailTemplate,
                  context: dict[str, Any], organization_id: uuid.UUID | None = None) -> None:
        """A message that is never deduplicated (each link is new)."""
        prefix = kind.removeprefix("auth.")
        self.email(
            OutgoingEmail(
                kind=kind,
                to_email=to_email,
                template=template,
                context=context,
                organization_id=organization_id,
                dedupe_key=f"{prefix}:{uuid.uuid4()}",
            )
        )

    def _add(self, delivery: Delivery, *, channel: str, status: str = "queued",
             **fields: Any) -> bool:
        new = NewNotification(
            id=uuid.uuid4(),
            organization_id=delivery.organization_id,
            booking_id=delivery.booking_id,
            kind=delivery.kind,
            channel=channel,
            status=status,
            dedupe_key=delivery.dedupe_key,
            **fields,
        )
        return self._store.add(new) is not None
