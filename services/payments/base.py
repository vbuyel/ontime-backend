"""Abstract classes of the payment domain (implementations live next to them)."""
from __future__ import annotations

import uuid
from abc import ABC, abstractmethod

from services.bookings.models import Booking
from services.payments.records import BookingPaymentRecord
from services.shared.base_event_handler import EventHandlingService
from services.shared.base_service import BaseService


class AbstractCardService(BaseService):
    """The client's card on file (a SetupIntent — saving a card is not a payment)."""

    @abstractmethod
    def start(self, booking_id: str) -> dict[str, str | None]:
        """Save a card for a freshly held booking. Nothing is charged yet."""

    @abstractmethod
    def detach_if_not_remembered(self, booking_id: uuid.UUID) -> None: ...


class AbstractChargeService(BaseService):
    @abstractmethod
    def confirm(self, booking_id: str) -> Booking:
        """Admin confirmation: charge once, then mark the booking confirmed."""


class AbstractRefundService(EventHandlingService):
    """Cancelling is free: whatever was collected is returned, fee included."""

    @abstractmethod
    def refund(self, booking: BookingPaymentRecord) -> None:
        """Return what was collected. Idempotent."""

    @abstractmethod
    def drop_intents(self, booking_id: uuid.UUID) -> None:
        """Cancel the booking's unfinished payment intents."""


class AbstractStripeCustomers(ABC):
    @abstractmethod
    def ensure(self, customer_id: uuid.UUID) -> str:
        """The client's Stripe customer id, created on first use."""


class AbstractCustomerNotices(ABC):
    @abstractmethod
    def send(self, booking: BookingPaymentRecord, subject: str, message: str, dedupe: str) -> None:
        """E-mail the booking's client (if they have an address)."""
