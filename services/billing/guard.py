"""Booking policy: an overdue business takes no new bookings (A.10)."""
from __future__ import annotations

import uuid

from core.config import settings
from services.bookings.ports import AbstractBookingPolicy
from services.exceptions import PaymentRequiredError

from .repository import AbstractBillingRepository

# Subscription statuses that restrict the business (A.10: functions are blocked).
BLOCKED_STATUSES = frozenset({"past_due", "unpaid", "canceled"})


class SubscriptionBookingGuard(AbstractBookingPolicy):
    def __init__(self, store: AbstractBillingRepository) -> None:
        self._store = store

    def check(self, organization_id: uuid.UUID, payment_type: str) -> None:
        if settings.is_development_mode:
            return
        sub = self._store.get_subscription(organization_id)
        if sub is not None and sub.status in BLOCKED_STATUSES:
            raise PaymentRequiredError(
                "The business subscription is overdue; new bookings are temporarily unavailable"
            )
