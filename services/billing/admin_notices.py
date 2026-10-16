"""Billing e-mails to the organization's admins."""
from __future__ import annotations

import uuid

from services.notifications.base import AbstractMessageQueue
from services.notifications.messages import Notice

from .base import AbstractAdminNotifier
from .repository import AbstractBillingRepository


class AdminNotifier(AbstractAdminNotifier):
    def __init__(self, store: AbstractBillingRepository, queue: AbstractMessageQueue) -> None:
        self._store = store
        self._queue = queue

    def notify_admins(
        self, organization_id: uuid.UUID, subject: str, message: str, dedupe: str
    ) -> None:
        for email in self._store.admin_emails(organization_id):
            self.notify(email, subject, message, f"{dedupe}:{email}", organization_id)

    def notify(
        self, email: str, subject: str, message: str, dedupe: str, organization_id: uuid.UUID
    ) -> None:
        self._queue.notice(
            Notice(
                to_email=email,
                subject=subject,
                message=message,
                dedupe_key=dedupe,
                organization_id=organization_id,
            )
        )
