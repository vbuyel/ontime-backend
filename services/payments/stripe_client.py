"""Stripe adapter. The only module that imports the ``stripe`` SDK."""
from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, cast

import stripe

from core.config import settings
from services.exceptions import ExternalServiceError
from services.logging import get_logger

from .ports import (
    Intent,
    InvalidSignature,
    InvoiceInfo,
    PaymentGateway,
    PaymentIntentRequest,
    SubscriptionInfo,
)

log = get_logger(__name__)


def _ts(value: int | None) -> datetime | None:
    return datetime.fromtimestamp(value, UTC) if value else None


def _params(**values: Any) -> Any:
    """Request parameters; the SDK's TypedDicts are stricter than its runtime."""
    return values


def _opts(idempotency_key: str | None = None) -> Any:
    return {"idempotency_key": idempotency_key} if idempotency_key else None


def _intent_params(request: PaymentIntentRequest) -> dict[str, Any]:
    params: dict[str, Any] = {
        "amount": request.amount_minor,
        "currency": request.currency.lower(),
        "customer": request.customer_id,
        "metadata": request.metadata,
    }
    if request.application_fee_minor is not None:
        params["application_fee_amount"] = request.application_fee_minor
    if request.destination_account:
        params["transfer_data"] = {"destination": request.destination_account}
    if request.payment_method:
        params["payment_method"] = request.payment_method
    if request.off_session:
        params.update(off_session=True, confirm=True)
    else:
        params["automatic_payment_methods"] = {"enabled": True}
    return params


def _declined(exc: stripe.CardError) -> Intent:
    raw_intent = getattr(exc.error, "payment_intent", None) if exc.error else None
    needs_client = getattr(exc, "code", "") == "authentication_required"
    return Intent(
        id=str(raw_intent["id"]) if raw_intent and "id" in raw_intent else "",
        status="requires_action" if needs_client else "failed",
        error=str(exc.user_message or exc.code)[:200],
    )


def _subscription_info(sub: Any) -> SubscriptionInfo:
    item_end = None
    items = getattr(sub, "items", None)
    if items and getattr(items, "data", None):
        item_end = getattr(items.data[0], "current_period_end", None)
    return SubscriptionInfo(
        id=sub.id,
        status=sub.status,
        current_period_end=_ts(item_end or getattr(sub, "current_period_end", None)),
        trial_end=_ts(getattr(sub, "trial_end", None)),
    )


def _existing_items(subscription: Any) -> dict[str, str]:
    """``price id -> subscription item id`` of the current line items."""
    existing: dict[str, str] = {}
    for item in getattr(getattr(subscription, "items", None), "data", None) or []:
        price = item.price
        existing[price if isinstance(price, str) else str(price.id)] = item.id
    return existing


def _item_changes(existing: dict[str, str], desired: dict[str, int]) -> list[dict[str, Any]]:
    """Update kept prices, add new ones, delete the ones no longer wanted."""
    changes: list[dict[str, Any]] = [
        {"id": existing[price_id], "quantity": quantity}
        if price_id in existing
        else {"price": price_id, "quantity": quantity}
        for price_id, quantity in desired.items()
    ]
    gone = [item_id for price_id, item_id in existing.items() if price_id not in desired]
    return changes + [{"id": item_id, "deleted": True} for item_id in gone]


class StripeGateway(PaymentGateway):
    configured = True

    def __init__(self, secret_key: str, webhook_secret: str) -> None:
        self._client = stripe.StripeClient(secret_key, max_network_retries=2)
        self._webhook_secret = webhook_secret

    # --- helpers ---
    @staticmethod
    def _wrap(exc: stripe.StripeError) -> ExternalServiceError:
        log.warning("stripe.error", error=type(exc).__name__, message=str(exc)[:300])
        return ExternalServiceError("Payment provider error")

    # --- customers / Connect ---
    def create_customer(
        self, *, email: str | None, name: str, metadata: dict[str, str], idempotency_key: str
    ) -> str:
        try:
            customer = self._client.v1.customers.create(
                params=_params(email=email, name=name, metadata=metadata),
                options=_opts(idempotency_key),
            )
        except stripe.StripeError as exc:
            raise self._wrap(exc) from exc
        return customer.id

    def create_connect_account(
        self, *, email: str | None, metadata: dict[str, str], idempotency_key: str
    ) -> str:
        try:
            account = self._client.v1.accounts.create(
                params={  # type: ignore[arg-type]
                    "type": "express",
                    "email": email,
                    "metadata": metadata,
                    "capabilities": {
                        "card_payments": {"requested": True},
                        "transfers": {"requested": True},
                    },
                },
                options=_opts(idempotency_key),
            )
        except stripe.StripeError as exc:
            raise self._wrap(exc) from exc
        return account.id

    def create_account_link(self, *, account_id: str, refresh_url: str, return_url: str) -> str:
        try:
            link = self._client.v1.account_links.create(
                params={
                    "account": account_id,
                    "refresh_url": refresh_url,
                    "return_url": return_url,
                    "type": "account_onboarding",
                }
            )
        except stripe.StripeError as exc:
            raise self._wrap(exc) from exc
        return link.url

    # --- intents ---
    def create_payment_intent(self, request: PaymentIntentRequest) -> Intent:
        try:
            pi = self._client.v1.payment_intents.create(
                params=_intent_params(request),  # type: ignore[arg-type]
                options=_opts(request.idempotency_key),
            )
        except stripe.CardError as exc:
            # Declined / authentication needed off-session: a business outcome, not an outage.
            return _declined(exc)
        except stripe.StripeError as exc:
            raise self._wrap(exc) from exc
        method = pi.payment_method if isinstance(pi.payment_method, str) else None
        return Intent(
            id=pi.id, status=pi.status, client_secret=pi.client_secret, payment_method=method
        )

    def create_setup_intent(
        self, *, customer_id: str, metadata: dict[str, str], idempotency_key: str
    ) -> Intent:
        try:
            si = self._client.v1.setup_intents.create(
                params={
                    "customer": customer_id,
                    "usage": "off_session",
                    "automatic_payment_methods": {"enabled": True},
                    "metadata": metadata,
                },
                options=_opts(idempotency_key),
            )
        except stripe.StripeError as exc:
            raise self._wrap(exc) from exc
        return Intent(id=si.id, status=si.status, client_secret=si.client_secret)

    def cancel_payment_intent(self, intent_id):  # type: ignore[no-untyped-def]
        try:
            self._client.v1.payment_intents.cancel(intent_id)
        except stripe.StripeError as exc:  # already succeeded / cancelled: nothing to do
            log.info("stripe.cancel_skipped", intent=intent_id, error=type(exc).__name__)

    def create_refund(  # type: ignore[no-untyped-def]
        self, *, payment_intent_id, refund_application_fee, reverse_transfer, idempotency_key
    ):
        params: dict[str, Any] = {"payment_intent": payment_intent_id}
        if refund_application_fee:
            params["refund_application_fee"] = True
        if reverse_transfer:
            params["reverse_transfer"] = True
        try:
            refund = self._client.v1.refunds.create(
                params=params,  # type: ignore[arg-type]
                options=_opts(idempotency_key),
            )
        except stripe.StripeError as exc:
            raise self._wrap(exc) from exc
        return refund.id

    def detach_payment_method(self, payment_method_id):  # type: ignore[no-untyped-def]
        try:
            self._client.v1.payment_methods.detach(payment_method_id)
        except stripe.StripeError as exc:
            log.info("stripe.detach_skipped", error=type(exc).__name__)

    # --- subscriptions / invoices ---
    def create_subscription(  # type: ignore[no-untyped-def]
        self, *, customer_id, items, trial_days, metadata, idempotency_key
    ):
        params: dict[str, Any] = {
            "customer": customer_id,
            "items": [{"price": item["price_id"], "quantity": item["quantity"]} for item in items],
            "metadata": metadata,
            "payment_behavior": "default_incomplete" if not trial_days else "allow_incomplete",
        }
        if trial_days:
            params["trial_period_days"] = trial_days
        try:
            sub = self._client.v1.subscriptions.create(
                params=params,  # type: ignore[arg-type]
                options=_opts(idempotency_key),
            )
        except stripe.StripeError as exc:
            raise self._wrap(exc) from exc
        return _subscription_info(sub)

    def sync_subscription_items(
        self, *, subscription_id: str, items: list[dict[str, Any]], idempotency_key: str
    ) -> None:
        """Reconcile line items. A price with quantity 0 is omitted by the caller."""
        try:
            current = self._client.v1.subscriptions.retrieve(subscription_id)
            desired = {item["price_id"]: item["quantity"] for item in items}
            self._client.v1.subscriptions.update(
                subscription_id,
                params={  # type: ignore[arg-type]
                    "items": _item_changes(_existing_items(current), desired),
                    "proration_behavior": "create_prorations",
                },
                options=_opts(idempotency_key),
            )
        except stripe.StripeError as exc:
            raise self._wrap(exc) from exc

    def create_invoice_item(  # type: ignore[no-untyped-def]
        self, *, customer_id, amount_minor, currency, description, idempotency_key
    ):
        try:
            item = self._client.v1.invoice_items.create(
                params={
                    "customer": customer_id,
                    "amount": amount_minor,
                    "currency": currency.lower(),
                    "description": description,
                },
                options=_opts(idempotency_key),
            )
        except stripe.StripeError as exc:
            raise self._wrap(exc) from exc
        return item.id

    def pay_invoice(self, invoice_id, *, payment_method=None):  # type: ignore[no-untyped-def]
        params: dict[str, Any] = {}
        if payment_method:
            params["payment_method"] = payment_method
        try:
            pay = self._client.v1.invoices.pay
            inv = pay(invoice_id, params=params or None)  # type: ignore[arg-type]
        except stripe.StripeError as exc:
            raise self._wrap(exc) from exc
        return InvoiceInfo(
            id=inv.id, status=inv.status or "", hosted_invoice_url=inv.hosted_invoice_url
        )

    def create_setup_checkout(
        self, *, customer_id: str, success_url: str, cancel_url: str, metadata: dict[str, str]
    ) -> str:
        try:
            session = self._client.v1.checkout.sessions.create(
                params={
                    "mode": "setup",
                    "customer": customer_id,
                    "success_url": success_url,
                    "cancel_url": cancel_url,
                    "metadata": metadata,
                }
            )
        except stripe.StripeError as exc:
            raise self._wrap(exc) from exc
        return cast(str, session.url)

    def create_subscription_checkout(  # type: ignore[no-untyped-def]
        self, *, customer_id, price_id, success_url, cancel_url, metadata
    ):
        try:
            session = self._client.v1.checkout.sessions.create(
                params={
                    "mode": "subscription",
                    "customer": customer_id,
                    "line_items": [{"price": price_id, "quantity": 1}],
                    "success_url": success_url,
                    "cancel_url": cancel_url,
                    "subscription_data": {"metadata": metadata},
                    "metadata": metadata,
                }
            )
        except stripe.StripeError as exc:
            raise self._wrap(exc) from exc
        return session.url

    def set_default_from_setup_intent(self, customer_id: str, setup_intent_id: str) -> None:
        try:
            si = self._client.v1.setup_intents.retrieve(setup_intent_id)
            pm = si.payment_method if isinstance(si.payment_method, str) else None
            if pm:
                self._client.v1.customers.update(
                    customer_id, params={"invoice_settings": {"default_payment_method": pm}}
                )
        except stripe.StripeError as exc:
            raise self._wrap(exc) from exc

    def cancel_subscription(self, subscription_id):  # type: ignore[no-untyped-def]
        try:
            self._client.v1.subscriptions.cancel(subscription_id)
        except stripe.StripeError as exc:
            log.info("stripe.cancel_subscription_skipped", error=type(exc).__name__)

    # --- webhooks ---
    def verify_event(self, payload: bytes, signature: str | None) -> dict[str, Any]:
        if not signature or not self._webhook_secret:
            raise InvalidSignature("missing signature or secret")
        try:
            stripe.Webhook.construct_event(payload, signature, self._webhook_secret)
        except (stripe.SignatureVerificationError, ValueError) as exc:
            raise InvalidSignature(str(exc)) from exc
        return json.loads(payload)


class DisabledGateway(PaymentGateway):
    """Used when ``STRIPE_SECRET_KEY`` is empty: every call is a clear 502."""

    configured = False

    def create_customer(self, *args: Any, **kwargs: Any) -> Any:
        raise ExternalServiceError("Stripe is not configured")

    def create_connect_account(self, *args: Any, **kwargs: Any) -> Any:
        raise ExternalServiceError("Stripe is not configured")

    def create_account_link(self, *args: Any, **kwargs: Any) -> Any:
        raise ExternalServiceError("Stripe is not configured")

    def create_payment_intent(self, *args: Any, **kwargs: Any) -> Any:
        raise ExternalServiceError("Stripe is not configured")

    def create_setup_intent(self, *args: Any, **kwargs: Any) -> Any:
        raise ExternalServiceError("Stripe is not configured")

    def cancel_payment_intent(self, *args: Any, **kwargs: Any) -> Any:
        raise ExternalServiceError("Stripe is not configured")

    def create_refund(self, *args: Any, **kwargs: Any) -> Any:
        raise ExternalServiceError("Stripe is not configured")

    def detach_payment_method(self, *args: Any, **kwargs: Any) -> Any:
        raise ExternalServiceError("Stripe is not configured")

    def create_subscription(self, *args: Any, **kwargs: Any) -> Any:
        raise ExternalServiceError("Stripe is not configured")

    def sync_subscription_items(self, *args: Any, **kwargs: Any) -> Any:
        raise ExternalServiceError("Stripe is not configured")

    def create_invoice_item(self, *args: Any, **kwargs: Any) -> Any:
        raise ExternalServiceError("Stripe is not configured")

    def pay_invoice(self, *args: Any, **kwargs: Any) -> Any:
        raise ExternalServiceError("Stripe is not configured")

    def create_setup_checkout(self, *args: Any, **kwargs: Any) -> Any:
        raise ExternalServiceError("Stripe is not configured")

    def create_subscription_checkout(self, *args: Any, **kwargs: Any) -> Any:
        raise ExternalServiceError("Stripe is not configured")

    def set_default_from_setup_intent(self, *args: Any, **kwargs: Any) -> Any:
        raise ExternalServiceError("Stripe is not configured")

    def cancel_subscription(self, *args: Any, **kwargs: Any) -> Any:
        raise ExternalServiceError("Stripe is not configured")

    def verify_event(self, payload: bytes, signature: str | None) -> dict[str, Any]:
        raise InvalidSignature("Stripe is not configured")


def build_gateway() -> PaymentGateway:
    if settings.stripe_secret_key:
        return StripeGateway(settings.stripe_secret_key, settings.stripe_webhook_secret)
    return DisabledGateway()
