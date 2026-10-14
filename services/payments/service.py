"""Customer payments: one charge per booking, after the admin confirms.

Money rules:

* The user fee is ``platform_fee_floor`` (0.99 BYN) in the service currency, or
  ``platform_fee_rate`` (3.5%) when that percent is greater than the floor.
* The client chooses ``on_site`` or ``prepaid`` when booking. A SetupIntent saves
  the card. That save is not a payment.
* The admin confirms the hold. That request charges the card once:
  ``on_site`` collects the platform fee; ``prepaid`` collects the service plus
  the fee (destination charge, ``application_fee_amount`` is the fee).
* No funds, a decline, or a charge that needs the client present cancels the booking.
* Cancelling is free: whatever was collected is refunded, fee included.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from core.config import settings
from services.bookings.models import Booking, BookingStatus, CancelledBy
from services.exceptions import ConflictError, DomainError, ExternalServiceError, ValidationError
from services.logging import get_logger
from services.shared.events import DomainEvent

from .money import money, to_minor, user_fee
from .protocols import PaymentGateway, PaymentStore
from .scenarios import (
    DEFAULT_ACQUIRING_RATE,
    PaymentBreakdown,
    PaymentScenario,
    calculate_payment_breakdown,
)

if TYPE_CHECKING:
    from services.bookings.service import BookingService
    from services.notifications.service import NotificationService

log = get_logger(__name__)

PAYMENT_TYPES = ("on_site", "prepaid")
# Payment statuses in which a refund may be owed.
_REFUNDABLE = {"paid": "full_payment", "fee_paid": "platform_fee"}
_CHARGE_KEYS = ("pay", "fee")


class PaymentService:
    def __init__(
        self,
        store: PaymentStore,
        gateway: PaymentGateway,
        bookings: BookingService,
        notifications: NotificationService | None = None,
    ) -> None:
        self._store = store
        self._gateway = gateway
        self._bookings = bookings
        self._notifications = notifications

    # ------------------------------------------------------------------
    # Pricing
    # ------------------------------------------------------------------
    @staticmethod
    def quote(service_amount: Decimal | float) -> tuple[Decimal, Decimal]:
        """``(platform_fee, service + fee)`` for a service price."""
        amount = money(service_amount)
        fee = user_fee(amount, settings.platform_fee_rate, settings.platform_fee_floor)
        return fee, money(amount + fee)

    @staticmethod
    def quote_breakdown(
        service_amount: Decimal | float,
        scenario: PaymentScenario | str = PaymentScenario.SCENARIO_A,
        acquiring_rate: Decimal = DEFAULT_ACQUIRING_RATE,
        currency: str = "BYN",
    ) -> PaymentBreakdown:
        """Detailed breakdown for Scenario A (Platform fee only) or Scenario B (Split payment)."""
        return calculate_payment_breakdown(
            service_amount=service_amount,
            scenario=scenario,
            acquiring_rate=acquiring_rate,
            currency=currency,
        )


    def require_online_payments(self, organization_id: uuid.UUID) -> None:
        org = self._store.get_organization_stripe(organization_id)
        if not org or not org["charges_enabled"] or not org["stripe_account_id"]:
            raise ConflictError("This business does not accept online payments yet")

    # ------------------------------------------------------------------
    # Start of a payment (called inside the booking request)
    # ------------------------------------------------------------------
    def start(self, booking_id: str) -> dict[str, str | None]:
        """Save a card for a freshly held booking. Nothing is charged yet."""
        booking = self._require_booking(booking_id)
        customer_id = self._stripe_customer(booking["customer_id"])
        metadata = {
            "booking_id": str(booking["id"]),
            "organization_id": str(booking["organization_id"]),
            "kind": "card_on_file",
        }
        try:
            intent = self._gateway.create_setup_intent(
                customer_id=customer_id,
                metadata=metadata,
                idempotency_key=f"setup:{booking['id']}",
            )
        except ExternalServiceError:
            self._abort_unpaid(booking["id"])
            raise
        self._store.update_booking_payment(booking["id"], payment_status="pending")
        return {"client_secret": intent.client_secret, "intent_type": "setup_intent"}

    def confirm(self, booking_id: str) -> Booking:
        """Admin confirmation: charge once, then mark the booking confirmed.

        A declined charge cancels the booking and that cancelled row is returned.
        A charge still settling with the bank leaves the booking ``held``.
        """
        current = self._bookings.get(booking_id)
        if current.status != BookingStatus.HELD or _window_closed(current):
            # Not held: the state machine rejects it. Window over: cancel, then 409.
            return self._bookings.transition(booking_id, BookingStatus.CONFIRMED)

        raw = self._require_booking(booking_id)
        if raw["payment_status"] in _REFUNDABLE:
            self._detach_if_not_remembered(raw["id"])
            return self._bookings.transition(booking_id, BookingStatus.CONFIRMED)
        if _charge_in_flight(raw):
            return self._bookings.get(booking_id)
        if raw["payment_status"] != "authorized" or not raw["stripe_payment_method_id"]:
            raise ConflictError("Save a card before this booking can be confirmed")

        outcome = self._charge_once(raw)
        if outcome != "succeeded":
            return self._bookings.get(booking_id)
        self._detach_if_not_remembered(raw["id"])
        try:
            return self._bookings.transition(booking_id, BookingStatus.CONFIRMED)
        except DomainError:
            # Charged, but the slot is no longer confirmable. Give the money back.
            self._refund(self._require_booking(booking_id))
            raise

    def _abort_unpaid(self, booking_id: uuid.UUID) -> None:
        try:
            self._bookings.cancel(str(booking_id), CancelledBy.SYSTEM, "payment_unavailable")
        except DomainError:
            log.exception("payment.abort_failed", booking_id=str(booking_id))

    def _stripe_customer(self, customer_id: uuid.UUID) -> str:
        customer = self._store.get_customer(customer_id)
        if customer is None:
            raise ValidationError("Customer not found")
        if customer["stripe_customer_id"]:
            return customer["stripe_customer_id"]
        created = self._gateway.create_customer(
            email=customer["email"],
            name=customer["name"],
            metadata={"customer_id": str(customer_id)},
            idempotency_key=f"customer:{customer_id}",
        )
        return self._store.set_customer_stripe_id(customer_id, created)

    # ------------------------------------------------------------------
    # Webhook reactions (idempotent: Stripe retries, the outbox retries)
    # ------------------------------------------------------------------
    def on_payment_intent_succeeded(self, intent: dict[str, Any]) -> None:
        meta = intent.get("metadata") or {}
        booking_id = meta.get("booking_id")
        if not booking_id:
            return
        kind = meta.get("kind", "full_payment")
        key = f"pay:{booking_id}" if kind == "full_payment" else f"fee:{booking_id}"
        tx = self._store.update_transaction(
            key, status="succeeded", stripe_payment_intent_id=intent["id"]
        )
        if tx is None:
            log.warning("payment.unknown_intent", intent=intent.get("id"))
            return
        pk = uuid.UUID(booking_id)
        paid_status = "paid" if kind == "full_payment" else "fee_paid"
        updated = self._store.update_booking_payment(
            pk,
            payment_status=paid_status,
            expected_from={"pending", "authorized", "fee_pending", "failed"},
        )
        if not updated:
            return
        booking = self._require_booking(str(pk))
        if booking["status"] == BookingStatus.HELD.value:
            try:
                self._bookings.transition(str(pk), BookingStatus.CONFIRMED)
            except DomainError:
                self._refund(self._require_booking(str(pk)))
                return
            self._detach_if_not_remembered(pk)
            return
        if booking["status"] != BookingStatus.CONFIRMED.value:
            self._refund(booking)
            return
        self._detach_if_not_remembered(pk)

    def on_payment_intent_failed(self, intent: dict[str, Any]) -> None:
        meta = intent.get("metadata") or {}
        booking_id = meta.get("booking_id")
        if not booking_id:
            return
        self._payment_failed(uuid.UUID(booking_id))

    def on_setup_intent_succeeded(self, intent: dict[str, Any]) -> None:
        booking_id = (intent.get("metadata") or {}).get("booking_id")
        payment_method = intent.get("payment_method")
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
        if booking is None:
            return
        if booking["status"] != BookingStatus.HELD.value:
            # Cancelled while the client was saving the card: do not keep it.
            self._gateway.detach_payment_method(payment_method)
            if updated:
                self._store.update_booking_payment(pk, payment_status="failed")
            return
        # Card is on file. The booking stays held until an admin confirms it.

    # ------------------------------------------------------------------
    # The one charge
    # ------------------------------------------------------------------
    def _charge_once(self, booking: dict) -> str:
        """Charge ``total_amount``. Returns ``succeeded``, ``processing``, or ``failed``."""
        spec = self._charge_spec(booking)
        pk = booking["id"]
        inflight = "pending" if spec["prepaid"] else "fee_pending"
        if not self._store.update_booking_payment(
            pk, payment_status=inflight, expected_from={"authorized"}
        ):
            return "processing"
        customer_id = self._stripe_customer(booking["customer_id"])
        self._store.upsert_transaction(
            booking_id=pk,
            customer_id=booking["customer_id"],
            organization_id=booking["organization_id"],
            amount=spec["amount"],
            currency=booking["price_currency"],
            status="pending",
            kind=spec["kind"],
            idempotency_key=spec["key"],
            platform_fee_amount=booking["platform_fee_amount"],
        )
        try:
            intent = self._gateway.create_payment_intent(
                amount_minor=to_minor(spec["amount"]),
                currency=booking["price_currency"],
                customer_id=customer_id,
                metadata={
                    "booking_id": str(pk),
                    "organization_id": str(booking["organization_id"]),
                    "kind": spec["kind"],
                },
                idempotency_key=spec["key"],
                application_fee_minor=spec["application_fee_minor"],
                destination_account=spec["destination"],
                payment_method=booking["stripe_payment_method_id"],
                off_session=True,
            )
        except ExternalServiceError:
            self._store.update_booking_payment(
                pk, payment_status="authorized", expected_from={inflight}
            )
            raise
        if intent.status == "succeeded":
            self._store.update_transaction(
                spec["key"], status="succeeded", stripe_payment_intent_id=intent.id or None
            )
            self._store.update_booking_payment(
                pk,
                payment_status=spec["paid_status"],
                expected_from={inflight, "authorized"},
            )
            return "succeeded"
        if intent.status == "processing":
            self._store.update_transaction(spec["key"], stripe_payment_intent_id=intent.id or None)
            return "processing"
        self._store.update_transaction(
            spec["key"],
            status="requires_action" if intent.status == "requires_action" else "failed",
            stripe_payment_intent_id=intent.id or None,
        )
        self._payment_failed(pk)
        return "failed"

    def _charge_spec(self, booking: dict) -> dict[str, Any]:
        prepaid = booking["payment_type"] == "prepaid"
        if prepaid:
            org = self._store.get_organization_stripe(booking["organization_id"]) or {}
            if not org.get("stripe_account_id"):
                raise ConflictError("This business does not accept online payments yet")
            return {
                "prepaid": True,
                "amount": booking["total_amount"],
                "kind": "full_payment",
                "key": f"pay:{booking['id']}",
                "application_fee_minor": to_minor(booking["platform_fee_amount"]),
                "destination": org["stripe_account_id"],
                "paid_status": "paid",
            }
        return {
            "prepaid": False,
            "amount": booking["total_amount"],
            "kind": "platform_fee",
            "key": f"fee:{booking['id']}",
            "application_fee_minor": None,
            "destination": None,
            "paid_status": "fee_paid",
        }

    def _payment_failed(self, booking_id: uuid.UUID) -> None:
        """A charge that did not go through cancels the booking."""
        for prefix in _CHARGE_KEYS:
            self._drop_intent(f"{prefix}:{booking_id}")
        self._store.update_booking_payment(booking_id, payment_status="failed")
        try:
            booking = self._require_booking(str(booking_id))
            self._bookings.cancel(str(booking_id), CancelledBy.SYSTEM, "payment_failed")
        except DomainError:
            return
        self._notify_customer(
            booking,
            "Your booking was cancelled",
            "We could not charge your card, so the booking was cancelled.",
            f"payment_failed:{booking_id}",
        )

    def _drop_intent(self, key: str) -> None:
        tx = self._store.get_transaction(key)
        if not tx or not tx.get("stripe_payment_intent_id"):
            return
        if tx["status"] in ("succeeded", "refunded"):
            return
        try:
            self._gateway.cancel_payment_intent(tx["stripe_payment_intent_id"])
        except ExternalServiceError:
            log.warning("payment.cancel_intent_failed", key=key)
        self._store.update_transaction(key, status="failed")

    def _detach_if_not_remembered(self, booking_id: uuid.UUID) -> None:
        booking = self._store.get_booking(booking_id)
        if booking and not booking["remember_card"] and booking["stripe_payment_method_id"]:
            self._gateway.detach_payment_method(booking["stripe_payment_method_id"])

    # ------------------------------------------------------------------
    # Cancellation -> refunds (event handler, runs in the worker)
    # ------------------------------------------------------------------
    def handle(self, event: DomainEvent) -> None:
        booking_id = event.data.get("booking_id")
        if not booking_id or event.name not in ("booking.cancelled", "booking.expired"):
            return
        booking = self._store.get_booking(uuid.UUID(booking_id))
        if booking is None:
            return
        status = booking["payment_status"]
        if status in _REFUNDABLE:
            self._refund(booking)
            return
        for prefix in _CHARGE_KEYS:
            self._drop_intent(f"{prefix}:{booking['id']}")
        if status != "failed":
            self._store.update_booking_payment(booking["id"], payment_status="failed")
        if booking["stripe_payment_method_id"] and not booking["remember_card"]:
            try:
                self._gateway.detach_payment_method(booking["stripe_payment_method_id"])
            except ExternalServiceError:
                log.warning("payment.detach_failed", booking_id=str(booking["id"]))

    def _refund(self, booking: dict) -> None:
        """Return what was collected (cancelling is free). Idempotent."""
        kind = _REFUNDABLE.get(booking["payment_status"])
        if kind is None:
            return
        source_key = f"pay:{booking['id']}" if kind == "full_payment" else f"fee:{booking['id']}"
        source = self._store.get_transaction(source_key)
        if source is None or not source["stripe_payment_intent_id"]:
            return
        refund_key = f"refund:{booking['id']}"
        self._store.upsert_transaction(
            booking_id=booking["id"],
            customer_id=booking["customer_id"],
            organization_id=booking["organization_id"],
            amount=source["amount"],
            currency=source["currency"],
            status="pending",
            kind="refund",
            idempotency_key=refund_key,
            stripe_payment_intent_id=source["stripe_payment_intent_id"],
            platform_fee_amount=source["platform_fee_amount"],
        )
        refund_id = self._gateway.create_refund(
            payment_intent_id=source["stripe_payment_intent_id"],
            # Destination charge: pull the money back from the business AND give the
            # platform fee back. A platform-fee-only charge needs neither.
            refund_application_fee=kind == "full_payment",
            reverse_transfer=kind == "full_payment",
            idempotency_key=refund_key,
        )
        self._store.update_transaction(refund_key, status="succeeded", provider_reference=refund_id)
        self._store.update_transaction(source_key, status="refunded")
        self._store.update_booking_payment(booking["id"], payment_status="refunded")
        self._notify_customer(
            booking,
            "Refund issued",
            "Your booking was cancelled and the payment has been refunded in full.",
            f"refund:{booking['id']}",
        )

    # ------------------------------------------------------------------
    def _require_booking(self, booking_id: str) -> dict:
        try:
            booking = self._store.get_booking(uuid.UUID(booking_id))
        except ValueError:
            booking = None
        if booking is None:
            raise ValidationError("Booking not found")
        return booking

    def _notify_customer(self, booking: dict, subject: str, message: str, dedupe: str) -> None:
        if self._notifications is None:
            return
        customer = self._store.get_customer(booking["customer_id"])
        if customer and customer["email"]:
            self._notifications.queue_notice(
                to_email=customer["email"],
                subject=subject,
                message=message,
                organization_id=booking["organization_id"],
                booking_id=booking["id"],
                dedupe_key=dedupe,
            )


def _window_closed(booking: Booking, now: datetime | None = None) -> bool:
    if booking.held_until is None:
        return False
    deadline = booking.held_until
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=UTC)
    return deadline < (now or datetime.now(UTC))


def _charge_in_flight(booking: dict) -> bool:
    """A confirm already started the charge and is waiting on the bank or the webhook."""
    if booking["payment_status"] == "fee_pending":
        return True
    return booking["payment_status"] == "pending" and bool(booking["stripe_payment_method_id"])
