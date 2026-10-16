"""Account events -> e-mails (the welcome message on ``user.registered``)."""
from __future__ import annotations

from services.email.models import EmailTemplate
from services.shared.base_event_handler import EventHandlingService
from services.shared.events import DomainEvent

from .base import AbstractMessageQueue
from .booking_notifier import dedupe, event_organization
from .messages import OutgoingEmail


class AccountNotifier(EventHandlingService):
    events = ("user.registered",)

    def __init__(self, queue: AbstractMessageQueue) -> None:
        self._queue = queue

    def handle(self, event: DomainEvent) -> None:
        if event.name != "user.registered":
            return
        self._queue.email(
            OutgoingEmail(
                kind=event.name,
                to_email=event.data["email"],
                template=EmailTemplate.WELCOME,
                context={"user_name": event.data.get("name", "")},
                organization_id=event_organization(event),
                dedupe_key=dedupe(event, "email"),
            )
        )
