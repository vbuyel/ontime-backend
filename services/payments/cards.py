"""The client's card on file: saved while booking, detached unless remembered."""
from __future__ import annotations

import uuid
from typing import Any

from core.config import settings
from services.bookings.base import AbstractBookingService
from services.bookings.models import BookingStatus, CancelledBy
from services.exceptions import DomainError, ExternalServiceError
from services.logging import get_logger

from .base import AbstractCardService, AbstractStripeCustomers
from .ports import PaymentGateway
from .repository import AbstractPaymentRepository
from .support import require_booking
from .webhooks_base import StripeEventConsumer

log = get_logger(__name__)


class CardService(AbstractCardService, StripeEventConsumer):
    event_types = ("setup_intent.succeeded",)

    def __init__(
        self,
        store: AbstractPaymentRepository,
        gateway: PaymentGateway,
        bookings: AbstractBookingService,
        customers: AbstractStripeCustomers,
    ) -> None:
        self._store = store
        self._gateway = gateway
        self._bookings = bookings
        self._customers = customers

    def start(self, booking_id: str) -> dict[str, str | None]:
        booking = require_booking(self._store, booking_id)
        if settings.is_development_mode:
            self._store.update_booking_payment(
                booking.id, payment_status="not_required", expected_from={"pending"}
            )
            return {"client_secret": None, "intent_type": None}
        metadata = {
            "booking_id": str(booking.id),
            "organization_id": str(booking.organization_id),
            "kind": "card_on_file",
        }
        try:
            intent = self._gateway.create_setup_intent(
                customer_id=self._customers.ensure(booking.customer_id),
                metadata=metadata,
                idempotency_key=f"setup:{booking.id}",
            )
        except ExternalServiceError:
            self._abort_unpaid(booking.id)
            raise
        self._store.update_booking_payment(booking.id, payment_status="pending")
        return {"client_secret": intent.client_secret, "intent_type": "setup_intent"}

    def detach_if_not_remembered(self, booking_id: uuid.UUID) -> None:
        booking = self._store.get_booking(booking_id)
        if booking and not booking.remember_card and booking.stripe_payment_method_id:
            self._gateway.detach_payment_method(booking.stripe_payment_method_id)

    def consume(self, event_type: str, obj: dict[str, Any]) -> None:
        """``setup_intent.succeeded``: the card is on file; the booking stays held."""
        booking_id = (obj.get("metadata") or {}).get("booking_id")
        payment_method = obj.get("payment_method")
        if not booking_id or not payment_method:
            return
        pk = uuid.UUID(booking_id)
        updated = self._store.update_booking_payment(
            pk,
            payment_status="authorized",
            payment_method_id=payment_method,
            expected_from={"pending"},
        )
        booking = self._store.get_booking(pk)
        if booking is not None and booking.status != BookingStatus.HELD.value:
            # Cancelled while the client was saving the card: do not keep it.
            self._gateway.detach_payment_method(payment_method)
            if updated:
                self._store.update_booking_payment(pk, payment_status="failed")

    def _abort_unpaid(self, booking_id: uuid.UUID) -> None:
        try:
            self._bookings.cancel(str(booking_id), CancelledBy.SYSTEM, "payment_unavailable")
        except DomainError:
            log.exception("payment.abort_failed", booking_id=str(booking_id))
