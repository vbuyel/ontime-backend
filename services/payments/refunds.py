"""Cancellation -> refunds (event handler, runs in the worker)."""
from __future__ import annotations

import uuid

from services.bookings.events import ENDED_EVENTS
from services.exceptions import ExternalServiceError
from services.logging import get_logger
from services.shared.events import DomainEvent

from .base import AbstractCustomerNotices, AbstractRefundService
from .ports import PaymentGateway
from .records import BookingPaymentRecord, TransactionRecord
from .repository import AbstractPaymentRepository

log = get_logger(__name__)

# Payment statuses in which a refund may be owed -> the kind of the charge to refund.
REFUNDABLE = {"paid": "full_payment", "fee_paid": "platform_fee"}
CHARGE_KEYS = ("pay", "fee")


class RefundService(AbstractRefundService):
    events = ENDED_EVENTS

    def __init__(
        self,
        store: AbstractPaymentRepository,
        gateway: PaymentGateway,
        notices: AbstractCustomerNotices,
    ) -> None:
        self._store = store
        self._gateway = gateway
        self._notices = notices

    def handle(self, event: DomainEvent) -> None:
        booking_id = event.data.get("booking_id")
        if not booking_id or event.name not in ENDED_EVENTS:
            return
        booking = self._store.get_booking(uuid.UUID(booking_id))
        if booking is None:
            return
        if booking.payment_status in REFUNDABLE:
            self.refund(booking)
        else:
            self._release(booking)

    def refund(self, booking: BookingPaymentRecord) -> None:
        kind = REFUNDABLE.get(booking.payment_status)
        if kind is None:
            return
        source_key = f"pay:{booking.id}" if kind == "full_payment" else f"fee:{booking.id}"
        source = self._store.get_transaction(source_key)
        if source is None or not source.stripe_payment_intent_id:
            return
        refund_key = self._record_refund(booking, source)
        refund_id = self._gateway.create_refund(
            payment_intent_id=source.stripe_payment_intent_id,
            # Destination charge: pull the money back from the business AND give the
            # platform fee back. A platform-fee-only charge needs neither.
            refund_application_fee=kind == "full_payment",
            reverse_transfer=kind == "full_payment",
            idempotency_key=refund_key,
        )
        self._mark_refunded(booking, refund_key, source_key, refund_id)

    def drop_intents(self, booking_id: uuid.UUID) -> None:
        for prefix in CHARGE_KEYS:
            self._drop_intent(f"{prefix}:{booking_id}")

    def _release(self, booking: BookingPaymentRecord) -> None:
        """Nothing was collected: stop pending intents and let the card go."""
        self.drop_intents(booking.id)
        if booking.payment_status != "failed":
            self._store.update_booking_payment(booking.id, payment_status="failed")
        if booking.stripe_payment_method_id and not booking.remember_card:
            try:
                self._gateway.detach_payment_method(booking.stripe_payment_method_id)
            except ExternalServiceError:
                log.warning("payment.detach_failed", booking_id=str(booking.id))

    def _drop_intent(self, key: str) -> None:
        tx = self._store.get_transaction(key)
        if not tx or not tx.stripe_payment_intent_id:
            return
        if tx.status in ("succeeded", "refunded"):
            return
        try:
            self._gateway.cancel_payment_intent(tx.stripe_payment_intent_id)
        except ExternalServiceError:
            log.warning("payment.cancel_intent_failed", key=key)
        self._store.update_transaction(key, status="failed")

    def _record_refund(self, booking: BookingPaymentRecord, source: TransactionRecord) -> str:
        refund_key = f"refund:{booking.id}"
        self._store.upsert_transaction(
            booking_id=booking.id,
            customer_id=booking.customer_id,
            organization_id=booking.organization_id,
            amount=source.amount,
            currency=source.currency,
            status="pending",
            kind="refund",
            idempotency_key=refund_key,
            stripe_payment_intent_id=source.stripe_payment_intent_id,
            platform_fee_amount=source.platform_fee_amount,
        )
        return refund_key

    def _mark_refunded(
        self, booking: BookingPaymentRecord, refund_key: str, source_key: str, refund_id: str
    ) -> None:
        self._store.update_transaction(refund_key, status="succeeded", provider_reference=refund_id)
        self._store.update_transaction(source_key, status="refunded")
        self._store.update_booking_payment(booking.id, payment_status="refunded")
        self._notices.send(
            booking,
            "Refund issued",
            "Your booking was cancelled and the payment has been refunded in full.",
            f"refund:{booking.id}",
        )
