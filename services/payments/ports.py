"""Ports of the payment domain: the abstract payment gateway and its value objects."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class Intent:
    """A PaymentIntent / SetupIntent as the domain sees it."""

    id: str
    status: str  # Stripe status: succeeded, requires_action, requires_payment_method, ...
    client_secret: str | None = None
    payment_method: str | None = None
    error: str | None = None


@dataclass(frozen=True, kw_only=True)
class PaymentIntentRequest:
    """One charge of a client's card; a destination charge when ``destination_account`` is set."""

    amount_minor: int
    currency: str
    customer_id: str
    metadata: dict[str, str]
    idempotency_key: str
    application_fee_minor: int | None = None
    destination_account: str | None = None
    payment_method: str | None = None
    off_session: bool = False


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


class PaymentGateway(ABC):
    """Abstract payment provider. Every mutating call carries an idempotency key."""

    #: ``False`` for the stand-in used when no provider is configured.
    configured: bool = True

    @abstractmethod
    def create_customer(
        self, *, email: str | None, name: str, metadata: dict[str, str], idempotency_key: str
    ) -> str: ...

    @abstractmethod
    def create_connect_account(
        self, *, email: str | None, metadata: dict[str, str], idempotency_key: str
    ) -> str: ...

    @abstractmethod
    def create_account_link(self, *, account_id: str, refresh_url: str, return_url: str) -> str: ...

    @abstractmethod
    def create_payment_intent(self, request: PaymentIntentRequest) -> Intent:
        """Create (and, off-session, confirm) a charge. A decline is an ``Intent``, not an error."""

    @abstractmethod
    def create_setup_intent(
        self, *, customer_id: str, metadata: dict[str, str], idempotency_key: str
    ) -> Intent: ...

    @abstractmethod
    def cancel_payment_intent(self, intent_id: str) -> None: ...

    @abstractmethod
    def create_refund(
        self,
        *,
        payment_intent_id: str,
        refund_application_fee: bool,
        reverse_transfer: bool,
        idempotency_key: str,
    ) -> str: ...

    @abstractmethod
    def detach_payment_method(self, payment_method_id: str) -> None: ...

    @abstractmethod
    def create_subscription(
        self,
        *,
        customer_id: str,
        items: list[dict[str, Any]],
        trial_days: int,
        metadata: dict[str, str],
        idempotency_key: str,
    ) -> SubscriptionInfo: ...

    @abstractmethod
    def sync_subscription_items(
        self,
        *,
        subscription_id: str,
        items: list[dict[str, Any]],
        idempotency_key: str,
    ) -> None:
        """Set the subscription's line items to ``items`` (``price_id``, ``quantity`` ≥ 1)."""
        ...

    @abstractmethod
    def create_invoice_item(
        self,
        *,
        customer_id: str,
        amount_minor: int,
        currency: str,
        description: str,
        idempotency_key: str,
    ) -> str: ...

    @abstractmethod
    def pay_invoice(self, invoice_id: str, *, payment_method: str | None = None) -> InvoiceInfo: ...

    @abstractmethod
    def create_setup_checkout(
        self, *, customer_id: str, success_url: str, cancel_url: str, metadata: dict[str, str]
    ) -> str: ...

    @abstractmethod
    def create_subscription_checkout(
        self,
        *,
        customer_id: str,
        price_id: str,
        success_url: str,
        cancel_url: str,
        metadata: dict[str, str],
    ) -> str: ...

    @abstractmethod
    def set_default_from_setup_intent(self, customer_id: str, setup_intent_id: str) -> None: ...

    @abstractmethod
    def cancel_subscription(self, subscription_id: str) -> None: ...

    @abstractmethod
    def verify_event(self, payload: bytes, signature: str | None) -> dict[str, Any]:
        """Check the webhook signature; raise ``InvalidSignature`` otherwise."""
        ...


class InvalidSignature(Exception):
    """The webhook signature is missing or wrong."""
