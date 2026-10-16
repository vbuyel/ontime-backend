"""The one charge per booking, when the admin confirms.

* ``on_site`` collects the platform fee; ``prepaid`` collects the service plus the fee
  (destination charge, ``application_fee_amount`` is the fee).
* No funds, a decline, or a charge that needs the client present cancels the booking.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from core.config import settings
from services.bookings.base import AbstractBookingService
from services.bookings.models import Booking, BookingStatus, CancelledBy
from services.exceptions import ConflictError, DomainError, ExternalServiceError
from services.logging import get_logger

from .base import (
    AbstractCardService,
    AbstractChargeService,
    AbstractCustomerNotices,
    AbstractRefundService,
    AbstractStripeCustomers,
)
from .money import to_minor
from .ports import Intent, PaymentGateway, PaymentIntentRequest
from .records import BookingPaymentRecord
from .refunds import REFUNDABLE
from .repository import AbstractPaymentRepository
from .support import ChargeSpec, require_booking
from .webhooks_base import StripeEventConsumer

log = get_logger(__name__)

SUCCEEDED = "payment_intent.succeeded"
PAID_FROM = {"pending", "authorized", "fee_pending", "failed"}


class ChargeService(AbstractChargeService, StripeEventConsumer):
    event_types = (SUCCEEDED, "payment_intent.payment_failed")

    def __init__(
        self,
        store: AbstractPaymentRepository,
        gateway: PaymentGateway,
        bookings: AbstractBookingService,
        collaborators: ChargeCollaborators,
    ) -> None:
        self._store = store
        self._gateway = gateway
        self._bookings = bookings
        self._cards = collaborators.cards
        self._refunds = collaborators.refunds
        self._customers = collaborators.customers
        self._notices = collaborators.notices

    # --- admin confirmation ---------------------------------------------
    def confirm(self, booking_id: str) -> Booking:
        """A decline cancels the booking (that row is returned); a charge still settling
        with the bank leaves it ``held``."""
        current = self._bookings.get(booking_id)
        if current.status != BookingStatus.HELD or window_closed(current):
            # Not held: the state machine rejects it. Window over: cancel, then 409.
            return self._bookings.transition(booking_id, BookingStatus.CONFIRMED)
        raw = require_booking(self._store, booking_id)
        if raw.payment_status in REFUNDABLE:
            self._cards.detach_if_not_remembered(raw.id)
            return self._bookings.transition(booking_id, BookingStatus.CONFIRMED)
        # Development mode (or a waived booking): confirm without Stripe.
        if raw.payment_status == "not_required" or settings.is_development_mode:
            return self._bookings.transition(booking_id, BookingStatus.CONFIRMED)
        if charge_in_flight(raw):
            return self._bookings.get(booking_id)
        if raw.payment_status != "authorized" or not raw.stripe_payment_method_id:
            raise ConflictError("Save a card before this booking can be confirmed")
        if self._charge_once(raw) != "succeeded":
            return self._bookings.get(booking_id)
        return self._confirm_paid(booking_id, raw.id)

    def _confirm_paid(self, booking_id: str, pk: uuid.UUID) -> Booking:
        self._cards.detach_if_not_remembered(pk)
        try:
            return self._bookings.transition(booking_id, BookingStatus.CONFIRMED)
        except DomainError:
            # Charged, but the slot is no longer confirmable. Give the money back.
            self._refunds.refund(require_booking(self._store, booking_id))
            raise

    # --- the charge -------------------------------------------------------
    def _charge_once(self, booking: BookingPaymentRecord) -> str:
        """Charge ``total_amount``. Returns ``succeeded``, ``processing``, or ``failed``."""
        spec = self._spec(booking)
        if not self._store.update_booking_payment(
            booking.id, payment_status=spec.in_flight_status, expected_from={"authorized"}
        ):
            return "processing"
        customer_id = self._customers.ensure(booking.customer_id)
        self._record_pending(booking, spec)
        intent = self._create_intent(booking, spec, customer_id)
        return self._settle(booking, spec, intent)

    def _spec(self, booking: BookingPaymentRecord) -> ChargeSpec:
        if booking.payment_type != "prepaid":
            return ChargeSpec.platform_fee(booking)
        org = self._store.get_organization_stripe(booking.organization_id)
        if org is None or not org.stripe_account_id:
            raise ConflictError("This business does not accept online payments yet")
        return ChargeSpec.prepaid_visit(booking, org.stripe_account_id)

    def _record_pending(self, booking: BookingPaymentRecord, spec: ChargeSpec) -> None:
        self._store.upsert_transaction(
            booking_id=booking.id,
            customer_id=booking.customer_id,
            organization_id=booking.organization_id,
            amount=spec.amount,
            currency=booking.price_currency,
            status="pending",
            kind=spec.kind,
            idempotency_key=spec.key,
            platform_fee_amount=booking.platform_fee_amount,
        )

    def _create_intent(
        self, booking: BookingPaymentRecord, spec: ChargeSpec, customer_id: str
    ) -> Intent:
        try:
            return self._gateway.create_payment_intent(_intent_request(booking, spec, customer_id))
        except ExternalServiceError:
            self._store.update_booking_payment(
                booking.id, payment_status="authorized", expected_from={spec.in_flight_status}
            )
            raise

    def _settle(self, booking: BookingPaymentRecord, spec: ChargeSpec, intent: Intent) -> str:
        intent_id = intent.id or None
        if intent.status == "succeeded":
            self._store.update_transaction(
                spec.key, status="succeeded", stripe_payment_intent_id=intent_id
            )
            self._store.update_booking_payment(
                booking.id,
                payment_status=spec.paid_status,
                expected_from={spec.in_flight_status, "authorized"},
            )
            return "succeeded"
        if intent.status == "processing":
            self._store.update_transaction(spec.key, stripe_payment_intent_id=intent_id)
            return "processing"
        failed = "requires_action" if intent.status == "requires_action" else "failed"
        self._store.update_transaction(spec.key, status=failed, stripe_payment_intent_id=intent_id)
        self._payment_failed(booking.id)
        return "failed"

    # --- webhooks ---------------------------------------------------------
    def consume(self, event_type: str, obj: dict[str, Any]) -> None:
        booking_id = (obj.get("metadata") or {}).get("booking_id")
        if not booking_id:
            return
        if event_type == SUCCEEDED:
            self._intent_succeeded(obj, booking_id)
        else:
            self._payment_failed(uuid.UUID(booking_id))

    def _intent_succeeded(self, intent: dict[str, Any], booking_id: str) -> None:
        kind = (intent.get("metadata") or {}).get("kind", "full_payment")
        prefix, paid_status = ("pay", "paid") if kind == "full_payment" else ("fee", "fee_paid")
        tx = self._store.update_transaction(
            f"{prefix}:{booking_id}", status="succeeded", stripe_payment_intent_id=intent["id"]
        )
        if tx is None:
            log.warning("payment.unknown_intent", intent=intent.get("id"))
            return
        pk = uuid.UUID(booking_id)
        if self._store.update_booking_payment(
            pk, payment_status=paid_status, expected_from=PAID_FROM
        ):
            self._settle_paid_booking(pk)

    def _settle_paid_booking(self, pk: uuid.UUID) -> None:
        """The money arrived (webhook): confirm a held booking, refund a dead one."""
        booking = require_booking(self._store, str(pk))
        if booking.status == BookingStatus.HELD.value:
            try:
                self._bookings.transition(str(pk), BookingStatus.CONFIRMED)
            except DomainError:
                self._refunds.refund(require_booking(self._store, str(pk)))
                return
        elif booking.status != BookingStatus.CONFIRMED.value:
            self._refunds.refund(booking)
            return
        self._cards.detach_if_not_remembered(pk)

    def _payment_failed(self, booking_id: uuid.UUID) -> None:
        """A charge that did not go through cancels the booking."""
        self._refunds.drop_intents(booking_id)
        self._store.update_booking_payment(booking_id, payment_status="failed")
        try:
            booking = require_booking(self._store, str(booking_id))
            self._bookings.cancel(str(booking_id), CancelledBy.SYSTEM, "payment_failed")
        except DomainError:
            return
        self._notices.send(
            booking,
            "Your booking was cancelled",
            "We could not charge your card, so the booking was cancelled.",
            f"payment_failed:{booking_id}",
        )


class ChargeCollaborators:
    """The services a charge works with (one argument instead of four)."""

    def __init__(
        self,
        cards: AbstractCardService,
        refunds: AbstractRefundService,
        customers: AbstractStripeCustomers,
        notices: AbstractCustomerNotices,
    ) -> None:
        self.cards = cards
        self.refunds = refunds
        self.customers = customers
        self.notices = notices


def _intent_request(
    booking: BookingPaymentRecord, spec: ChargeSpec, customer_id: str
) -> PaymentIntentRequest:
    """An off-session charge of the saved card (the client is not present)."""
    return PaymentIntentRequest(
        amount_minor=to_minor(spec.amount),
        currency=booking.price_currency,
        customer_id=customer_id,
        metadata=_charge_metadata(booking, spec),
        idempotency_key=spec.key,
        application_fee_minor=spec.application_fee_minor,
        destination_account=spec.destination,
        payment_method=booking.stripe_payment_method_id,
        off_session=True,
    )


def _charge_metadata(booking: BookingPaymentRecord, spec: ChargeSpec) -> dict[str, str]:
    return {
        "booking_id": str(booking.id),
        "organization_id": str(booking.organization_id),
        "kind": spec.kind,
    }


def window_closed(booking: Booking, now: datetime | None = None) -> bool:
    if booking.held_until is None:
        return False
    deadline = booking.held_until
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=UTC)
    return deadline < (now or datetime.now(UTC))


def charge_in_flight(booking: BookingPaymentRecord) -> bool:
    """A confirm already started the charge and is waiting on the bank or the webhook."""
    if booking.payment_status == "fee_pending":
        return True
    return booking.payment_status == "pending" and bool(booking.stripe_payment_method_id)
