"""Booking policy: a business without a ready Stripe account takes no bookings."""
from __future__ import annotations

import uuid

from core.config import settings
from services.bookings.ports import AbstractBookingPolicy
from services.exceptions import ConflictError

from .repository import AbstractPaymentRepository
from .support import accepts_online_payments


class OnlinePaymentsBookingGuard(AbstractBookingPolicy):
    def __init__(self, store: AbstractPaymentRepository) -> None:
        self._store = store

    def check(self, organization_id: uuid.UUID, payment_type: str) -> None:
        if settings.is_development_mode:
            return
        if not accepts_online_payments(self._store.get_organization_stripe(organization_id)):
            raise ConflictError("This business does not accept online payments yet")
