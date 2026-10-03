"""Customer payments: online payment, card-on-file, the user fee, refunds.

Money rules:

* The user fee is ``platform_fee_floor`` (2.60) in the service currency, or
  ``platform_fee_rate`` (3.5%) when that percent is greater than the floor.
* ``pay_now`` — one PaymentIntent for ``service + fee`` with ``application_fee_amount``
  and a destination charge to the business. The fee is not charged again. The booking
  is confirmed by the webhook.
* ``pay_later`` / ``cash``, visit more than ``fee_charge_lead_hours`` away — nothing is
  charged now. A SetupIntent saves the card; the fee alone is charged off-session when
  the lead time is reached.
* ``pay_later`` / ``cash``, visit inside that window — a PaymentIntent charges the fee
  immediately. The service is still paid at the venue (or in cash).
* Cancelling is always free: whatever was collected is refunded, fee included.
* A fee that cannot be collected cancels the booking.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from core.config import settings
from services.bookings.models import BookingStatus, CancelledBy
from services.exceptions import ConflictError, DomainError, ExternalServiceError, ValidationError
from services.logging import get_logger
from services.shared.events import DomainEvent

from .money import money, to_minor, user_fee
from .protocols import PaymentGateway, PaymentStore

if TYPE_CHECKING:
    from services.bookings.service import BookingService
    from services.notifications.service import NotificationService

log = get_logger(__name__)

PAYMENT_TYPES = ("none", "pay_now", "pay_later", "cash")
# Payment statuses in which a refund may be owed.
_REFUNDABLE = {"paid": "full_payment", "fee_paid": "platform_fee"}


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
        """``(platform_fee, total)`` for a service price (snapshotted into the booking)."""
        amount = money(service_amount)
        fee = user_fee(amount, settings.platform_fee_rate, settings.platform_fee_floor)
        return fee, money(amount + fee)

    def require_online_payments(self, organization_id: uuid.UUID) -> None:
        org = self._store.get_organization_stripe(organization_id)
        if not org or not org["charges_enabled"] or not org["stripe_account_id"]:
            raise ConflictError("This business does not accept online payments yet")

    # ------------------------------------------------------------------
    # Start of a payment (called inside the booking request)
    # ------------------------------------------------------------------
    def start(self, booking_id: str) -> dict[str, str | None]:
        """Create the Stripe intent for a freshly held booking; returns the client secret."""
        booking = self._require_booking(booking_id)
        ptype = booking["payment_type"]
        if ptype == "none":
            return {"client_secret": None, "intent_type": None}

        customer_id = self._stripe_customer(booking["customer_id"])
        metadata = {"booking_id": str(booking["id"]), "organization_id": str(booking["organization_id"])}
        try:
            if ptype == "pay_now":
                org = self._store.get_organization_stripe(booking["organization_id"]) or {}
                intent = self._gateway.create_payment_intent(
                    amount_minor=to_minor(booking["total_amount"]),
                    currency=booking["price_currency"],
                    customer_id=customer_id,
                    metadata={**metadata, "kind": "full_payment"},
                    idempotency_key=f"pay:{booking['id']}",
                    application_fee_minor=to_minor(booking["platform_fee_amount"]),
                    destination_account=org.get("stripe_account_id"),
                )
                self._store.upsert_transaction(
                    booking_id=booking["id"],
                    customer_id=booking["customer_id"],
                    organization_id=booking["organization_id"],
                    amount=booking["total_amount"],
                    currency=booking["price_currency"],
                    status="pending",
                    kind="full_payment",
                    idempotency_key=f"pay:{booking['id']}",
                    stripe_payment_intent_id=intent.id,
                    platform_fee_amount=booking["platform_fee_amount"],
                )
                kind = "payment_intent"
            elif self._fee_due_at_booking(booking) and booking["platform_fee_amount"] > 0:
                # Inside the lead window the client is present, so the fee is collected
                # now. A later off-session run will not see this booking: it stays
                # ``pending`` until the webhook, then ``fee_paid``.
                intent = self._gateway.create_payment_intent(
                    amount_minor=to_minor(booking["platform_fee_amount"]),
                    currency=booking["price_currency"],
                    customer_id=customer_id,
                    metadata={**metadata, "kind": "platform_fee"},
                    idempotency_key=f"fee:{booking['id']}",
                )
                self._store.upsert_transaction(
                    booking_id=booking["id"],
                    customer_id=booking["customer_id"],
                    organization_id=booking["organization_id"],
                    amount=booking["platform_fee_amount"],
                    currency=booking["price_currency"],
                    status="pending",
                    kind="platform_fee",
                    idempotency_key=f"fee:{booking['id']}",
                    stripe_payment_intent_id=intent.id,
                    platform_fee_amount=booking["platform_fee_amount"],
                )
                kind = "payment_intent"
            else:
                intent = self._gateway.create_setup_intent(
                    customer_id=customer_id,
                    metadata={**metadata, "kind": "card_on_file"},
                    idempotency_key=f"setup:{booking['id']}",
                )
                kind = "setup_intent"
        except ExternalServiceError:
            self._abort_unpaid(booking["id"])
            raise
        self._store.update_booking_payment(booking["id"], payment_status="pending")
        return {"client_secret": intent.client_secret, "intent_type": kind}

    def _abort_unpaid(self, booking_id: uuid.UUID) -> None:
        try:
            self._bookings.transition(
                str(booking_id), BookingStatus.CANCELLED, CancelledBy.SYSTEM, "payment_unavailable"
            )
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
        if kind == "platform_fee":
            updated = self._store.update_booking_payment(
                pk,
                payment_status="fee_paid",
                expected_from={"pending", "authorized", "fee_pending"},
            )
            if not updated:
                return
            booking = self._require_booking(str(pk))
            if booking["status"] == BookingStatus.HELD:
                # Charged at booking time, while the visit was already inside the window.
                self._confirm_or_refund(pk)
                return
            self._detach_if_not_remembered(pk)
            return
        updated = self._store.update_booking_payment(
            pk, payment_status="paid", expected_from={"pending", "failed"}
        )
        if updated:
            self._confirm_or_refund(pk)

    def on_payment_intent_failed(self, intent: dict[str, Any]) -> None:
        meta = intent.get("metadata") or {}
        booking_id = meta.get("booking_id")
        if not booking_id:
            return
        if meta.get("kind") == "platform_fee":
            self._fee_failed(uuid.UUID(booking_id))
            return
        # pay_now: the customer may retry with another card until the hold expires.
        self._store.update_transaction(f"pay:{booking_id}", status="failed")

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
        if not updated:
            return  # redelivery, or the booking is already settled
        try:
            self._bookings.transition(str(pk), BookingStatus.CONFIRMED)
        except DomainError:
            # Hold ran out / booking cancelled meanwhile: no booking, no stored card.
            self._gateway.detach_payment_method(payment_method)
            self._store.update_booking_payment(pk, payment_status="failed")

    def _confirm_or_refund(self, booking_id: uuid.UUID) -> None:
        try:
            self._bookings.transition(str(booking_id), BookingStatus.CONFIRMED)
        except DomainError as exc:
            # Paid for a slot that is gone (hold expired / cancelled): give the money back.
            log.warning("payment.paid_but_unbookable", booking_id=str(booking_id), reason=str(exc))
            self._refund(self._require_booking(str(booking_id)))

    # ------------------------------------------------------------------
    # Platform fee (pay_later / cash), the "T-5h" rule
    # ------------------------------------------------------------------
    def charge_due_fees(self, now: datetime | None = None, limit: int = 100) -> int:
        """Charge the fee of every confirmed pay-later booking starting within the lead time.

        Safe to run twice: the transaction row and the Stripe call share the idempotency
        key ``fee:{booking_id}``, and a charged booking leaves the selection.
        """
        now = now or datetime.now(UTC)
        due = self._store.list_due_fee_bookings(
            now + timedelta(hours=settings.fee_charge_lead_hours), limit
        )
        charged = 0
        for booking in due:
            try:
                if self._charge_fee(booking):
                    charged += 1
            except DomainError:
                log.exception("payment.fee_charge_error", booking_id=str(booking["id"]))
        return charged

    def _charge_fee(self, booking: dict) -> bool:
        pk = booking["id"]
        key = f"fee:{pk}"
        if not booking["stripe_payment_method_id"] or booking["platform_fee_amount"] <= 0:
            self._fee_failed(pk)
            return False
        self._store.update_booking_payment(
            pk, payment_status="fee_pending", expected_from={"authorized"}
        )
        customer_id = self._stripe_customer(booking["customer_id"])
        self._store.upsert_transaction(
            booking_id=pk,
            customer_id=booking["customer_id"],
            organization_id=booking["organization_id"],
            amount=booking["platform_fee_amount"],
            currency=booking["price_currency"],
            status="pending",
            kind="platform_fee",
            idempotency_key=key,
            platform_fee_amount=booking["platform_fee_amount"],
        )
        intent = self._gateway.create_payment_intent(
            amount_minor=to_minor(booking["platform_fee_amount"]),
            currency=booking["price_currency"],
            customer_id=customer_id,
            metadata={
                "booking_id": str(pk),
                "organization_id": str(booking["organization_id"]),
                "kind": "platform_fee",
            },
            idempotency_key=key,
            payment_method=booking["stripe_payment_method_id"],
            off_session=True,
        )
        if intent.status == "succeeded":
            self._store.update_transaction(
                key, status="succeeded", stripe_payment_intent_id=intent.id or None
            )
            self._store.update_booking_payment(
                pk, payment_status="fee_paid", expected_from={"authorized", "fee_pending"}
            )
            self._detach_if_not_remembered(pk)
            return True
        if intent.status == "processing":
            self._store.update_transaction(key, stripe_payment_intent_id=intent.id or None)
            return False  # the webhook settles it
        self._store.update_transaction(
            key,
            status="requires_action" if intent.status == "requires_action" else "failed",
            stripe_payment_intent_id=intent.id or None,
        )
        self._fee_failed(pk)
        return False

    def _fee_due_at_booking(self, booking: dict) -> bool:
        """True when the visit is already inside the lead window, so the fee is due now."""
        start = booking["starts_at"]
        if start.tzinfo is None:
            start = start.replace(tzinfo=UTC)
        lead = timedelta(hours=settings.fee_charge_lead_hours)
        return start.astimezone(UTC) <= datetime.now(UTC) + lead

    def _fee_failed(self, booking_id: uuid.UUID) -> None:
        """A fee that did not go through cancels the booking. The open intent is dropped."""
        tx = self._store.get_transaction(f"fee:{booking_id}")
        if tx and tx.get("stripe_payment_intent_id"):
            self._gateway.cancel_payment_intent(tx["stripe_payment_intent_id"])
            self._store.update_transaction(f"fee:{booking_id}", status="failed")
        self._store.update_booking_payment(booking_id, payment_status="failed")
        try:
            booking = self._require_booking(str(booking_id))
            self._bookings.transition(
                str(booking_id), BookingStatus.CANCELLED, CancelledBy.SYSTEM, "fee_payment_failed"
            )
        except DomainError:
            return  # already cancelled / finished
        self._notify_customer(
            booking,
            "Your booking was cancelled",
            "We could not charge your card for the booking fee, so the booking was cancelled.",
            f"fee_failed:{booking_id}",
        )

    def _detach_if_not_remembered(self, booking_id: uuid.UUID) -> None:
        booking = self._store.get_booking(booking_id)
        if booking and not booking["remember_card"] and booking["stripe_payment_method_id"]:
            self._gateway.detach_payment_method(booking["stripe_payment_method_id"])

    # ------------------------------------------------------------------
    # Cancellation / expiry -> refunds (event handler, runs in the worker)
    # ------------------------------------------------------------------
    def handle(self, event: DomainEvent) -> None:
        booking_id = event.data.get("booking_id")
        if not booking_id or event.name not in ("booking.cancelled", "booking.expired"):
            return
        booking = self._store.get_booking(uuid.UUID(booking_id))
        if booking is None or booking["payment_type"] == "none":
            return
        status = booking["payment_status"]
        if status in _REFUNDABLE:
            self._refund(booking)
        elif status == "pending" and booking["payment_type"] == "pay_now":
            tx = self._store.get_transaction(f"pay:{booking_id}")
            if tx and tx["stripe_payment_intent_id"]:
                self._gateway.cancel_payment_intent(tx["stripe_payment_intent_id"])
            self._store.update_transaction(f"pay:{booking_id}", status="failed")
            self._store.update_booking_payment(booking["id"], payment_status="failed")
        elif status == "pending" and booking["payment_type"] in ("pay_later", "cash"):
            # Fee collected at booking time: drop the intent if the hold ends unpaid.
            tx = self._store.get_transaction(f"fee:{booking_id}")
            if tx and tx["stripe_payment_intent_id"]:
                self._gateway.cancel_payment_intent(tx["stripe_payment_intent_id"])
                self._store.update_transaction(f"fee:{booking_id}", status="failed")
                self._store.update_booking_payment(booking["id"], payment_status="failed")
        elif (
            status in ("authorized", "fee_pending", "pending")
            and booking["stripe_payment_method_id"]
            and not booking["remember_card"]
        ):
            self._gateway.detach_payment_method(booking["stripe_payment_method_id"])

    def _refund(self, booking: dict) -> None:
        """Return what was collected (cancelling is free — A.5). Idempotent."""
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
            # platform fee back; a plain platform charge (the T-5h fee) needs neither.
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
