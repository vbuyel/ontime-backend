"""Ports of the payment domain: the Stripe gateway and the storage."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol


@dataclass(frozen=True)
class Intent:
    """A PaymentIntent / SetupIntent as the domain sees it."""

    id: str
    status: str  # Stripe status: succeeded, requires_action, requires_payment_method, ...
    client_secret: str | None = None
    payment_method: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class SubscriptionInfo:
    id: str
    status: str
    current_period_end: datetime | None = None
    trial_end: datetime | None = None


@dataclass(frozen=True)
class InvoiceInfo:
    id: str
    status: str
    hosted_invoice_url: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


class PaymentGateway(Protocol):
    """Thin adapter over the Stripe SDK. Every mutating call carries an idempotency key."""

    def create_customer(
        self, *, email: str | None, name: str, metadata: dict[str, str], idempotency_key: str
    ) -> str: ...

    def create_connect_account(
        self, *, email: str | None, metadata: dict[str, str], idempotency_key: str
    ) -> str: ...

    def create_account_link(self, *, account_id: str, refresh_url: str, return_url: str) -> str: ...

    def create_payment_intent(
        self,
        *,
        amount_minor: int,
        currency: str,
        customer_id: str,
        metadata: dict[str, str],
        idempotency_key: str,
        application_fee_minor: int | None = None,
        destination_account: str | None = None,
        payment_method: str | None = None,
        off_session: bool = False,
    ) -> Intent: ...

    def create_setup_intent(
        self, *, customer_id: str, metadata: dict[str, str], idempotency_key: str
    ) -> Intent: ...

    def cancel_payment_intent(self, intent_id: str) -> None: ...

    def create_refund(
        self,
        *,
        payment_intent_id: str,
        refund_application_fee: bool,
        reverse_transfer: bool,
        idempotency_key: str,
    ) -> str: ...

    def detach_payment_method(self, payment_method_id: str) -> None: ...

    def create_subscription(
        self,
        *,
        customer_id: str,
        items: list[dict[str, Any]],
        trial_days: int,
        metadata: dict[str, str],
        idempotency_key: str,
    ) -> SubscriptionInfo: ...

    def sync_subscription_items(
        self,
        *,
        subscription_id: str,
        items: list[dict[str, Any]],
        idempotency_key: str,
    ) -> None:
        """Set the subscription's line items to ``items`` (``price_id``, ``quantity`` ≥ 1)."""
        ...

    def create_invoice_item(
        self,
        *,
        customer_id: str,
        amount_minor: int,
        currency: str,
        description: str,
        idempotency_key: str,
    ) -> str: ...

    def pay_invoice(self, invoice_id: str, *, payment_method: str | None = None) -> InvoiceInfo: ...

    def create_setup_checkout(
        self, *, customer_id: str, success_url: str, cancel_url: str, metadata: dict[str, str]
    ) -> str: ...

    def create_subscription_checkout(
        self,
        *,
        customer_id: str,
        price_id: str,
        success_url: str,
        cancel_url: str,
        metadata: dict[str, str],
    ) -> str: ...

    def set_default_from_setup_intent(self, customer_id: str, setup_intent_id: str) -> None: ...

    def cancel_subscription(self, subscription_id: str) -> None: ...

    def verify_event(self, payload: bytes, signature: str | None) -> dict[str, Any]:
        """Check the webhook signature; raise ``InvalidSignature`` otherwise."""
        ...


class InvalidSignature(Exception):
    """The webhook signature is missing or wrong."""


class PaymentStore(Protocol):
    # --- bookings ---
    def get_booking(self, booking_id: uuid.UUID) -> dict | None: ...

    def update_booking_payment(
        self,
        booking_id: uuid.UUID,
        *,
        payment_status: str | None = None,
        payment_method_id: str | None = None,
        expected_from: set[str] | None = None,
    ) -> bool: ...

    # --- customers / organizations ---
    def get_customer(self, customer_id: uuid.UUID) -> dict | None: ...

    def set_customer_stripe_id(self, customer_id: uuid.UUID, stripe_id: str) -> str: ...

    def get_organization_stripe(self, organization_id: uuid.UUID) -> dict | None: ...

    # --- transactions ---
    def upsert_transaction(self, **fields: Any) -> dict: ...

    def update_transaction(self, idempotency_key: str, **fields: Any) -> dict | None: ...

    def get_transaction(self, idempotency_key: str) -> dict | None: ...

    def get_transaction_by_intent(self, intent_id: str) -> dict | None: ...

    # --- webhook events ---
    def record_event(self, event_id: str, event_type: str, payload: dict[str, Any]) -> bool: ...

    def get_event(self, event_id: str) -> dict | None: ...

    def mark_event_processed(self, event_id: str) -> None: ...
