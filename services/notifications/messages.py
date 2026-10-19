"""Parameter objects for the message queue (one value instead of many arguments)."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from services.email.models import EmailTemplate
from services.messaging.ports import Keyboard


@dataclass(frozen=True, kw_only=True)
class Delivery:
    """Where a queued message belongs and how duplicates are recognised."""

    kind: str
    organization_id: uuid.UUID | None = None
    booking_id: uuid.UUID | None = None
    dedupe_key: str | None = None

    def email(
        self, to_email: str, template: EmailTemplate, context: dict[str, Any]
    ) -> OutgoingEmail:
        """This delivery as an e-mail to *to_email*."""
        return OutgoingEmail(
            kind=self.kind,
            organization_id=self.organization_id,
            booking_id=self.booking_id,
            dedupe_key=self.dedupe_key,
            to_email=to_email,
            template=template,
            context=context,
        )


@dataclass(frozen=True, kw_only=True)
class OutgoingEmail(Delivery):
    to_email: str
    template: EmailTemplate
    context: dict[str, Any]


@dataclass(frozen=True, kw_only=True)
class OutgoingTelegram(Delivery):
    chat_id: int
    text: str
    buttons: Keyboard = ()


@dataclass(frozen=True, kw_only=True)
class Notice:
    """A short transactional e-mail (payments, billing, integrations)."""

    to_email: str
    subject: str
    message: str
    dedupe_key: str
    organization_id: uuid.UUID | None = None
    booking_id: uuid.UUID | None = None
