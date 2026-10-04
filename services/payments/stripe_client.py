"""Stripe adapter. The only module that imports the ``stripe`` SDK."""
from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import stripe

from core.config import settings
from services.exceptions import ExternalServiceError
from services.logging import get_logger

from .protocols import Intent, InvalidSignature, InvoiceInfo, SubscriptionInfo

log = get_logger(__name__)


def _ts(value: int | None) -> datetime | None:
    return datetime.fromtimestamp(value, UTC) if value else None


def _opts(idempotency_key: str | None = None) -> Any:
    return {"idempotency_key": idempotency_key} if idempotency_key else None


class StripeGateway:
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
    def create_customer(self, *, email, name, metadata, idempotency_key):  # type: ignore[no-untyped-def]
        try:
            customer = self._client.v1.customers.create(
                params={"email": email, "name": name, "metadata": metadata},
                options=_opts(idempotency_key),
            )
        except stripe.StripeError as exc:
            raise self._wrap(exc) from exc
        return customer.id

    def create_connect_account(self, *, email, metadata, idempotency_key):  # type: ignore[no-untyped-def]
        try:
            account = self._client.v1.accounts.create(
                params={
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

    def create_account_link(self, *, account_id, refresh_url, return_url):  # type: ignore[no-untyped-def]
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
    def create_payment_intent(  # type: ignore[no-untyped-def]
        self,
        *,
        amount_minor,
        currency,
        customer_id,
        metadata,
        idempotency_key,
        application_fee_minor=None,
        destination_account=None,
        payment_method=None,
        off_session=False,
    ):
        params: dict[str, Any] = {
            "amount": amount_minor,
            "currency": currency.lower(),
            "customer": customer_id,
            "metadata": metadata,
        }
        if application_fee_minor is not None:
            params["application_fee_amount"] = application_fee_minor
        if destination_account:
            params["transfer_data"] = {"destination": destination_account}
        if payment_method:
            params["payment_method"] = payment_method
        if off_session:
            params.update(off_session=True, confirm=True)
        else:
            params["automatic_payment_methods"] = {"enabled": True}
        try:
            pi = self._client.v1.payment_intents.create(
                params=params,  # type: ignore[arg-type]
                options=_opts(idempotency_key),
            )
        except stripe.CardError as exc:
            # Declined / authentication needed off-session: a business outcome, not an outage.
            raw_intent = getattr(exc.error, "payment_intent", None) if exc.error else None
            return Intent(
                id=str(raw_intent["id"]) if raw_intent and "id" in raw_intent else "",
                status="requires_action"
                if getattr(exc, "code", "") == "authentication_required"
                else "failed",
                error=str(exc.user_message or exc.code)[:200],
            )
        except stripe.StripeError as exc:
            raise self._wrap(exc) from exc
        return Intent(
            id=pi.id,
            status=pi.status,
            client_secret=pi.client_secret,
            payment_method=pi.payment_method if isinstance(pi.payment_method, str) else None,
        )

    def create_setup_intent(self, *, customer_id, metadata, idempotency_key):  # type: ignore[no-untyped-def]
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

    def sync_subscription_items(self, *, subscription_id, items, idempotency_key):  # type: ignore[no-untyped-def]
        """Reconcile line items. A price with quantity 0 is omitted by the caller."""
        try:
            current = self._client.v1.subscriptions.retrieve(subscription_id)
        except stripe.StripeError as exc:
            raise self._wrap(exc) from exc
        existing: dict[str, str] = {}
        data = getattr(getattr(current, "items", None), "data", None) or []
        for item in data:
            price = item.price
            price_id = price if isinstance(price, str) else str(price.id)
            existing[price_id] = item.id
        desired = {item["price_id"]: item["quantity"] for item in items}
        payload: list[dict[str, Any]] = []
        for price_id, quantity in desired.items():
            if price_id in existing:
                payload.append({"id": existing[price_id], "quantity": quantity})
            else:
                payload.append({"price": price_id, "quantity": quantity})
        for price_id, item_id in existing.items():
            if price_id not in desired:
                payload.append({"id": item_id, "deleted": True})
        try:
            self._client.v1.subscriptions.update(
                subscription_id,
                params={"items": payload, "proration_behavior": "create_prorations"},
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
            inv = self._client.v1.invoices.pay(invoice_id, params=params or None)  # type: ignore[arg-type]
        except stripe.StripeError as exc:
            raise self._wrap(exc) from exc
        return InvoiceInfo(id=inv.id, status=inv.status or "", hosted_invoice_url=inv.hosted_invoice_url)

    def create_setup_checkout(self, *, customer_id, success_url, cancel_url, metadata):  # type: ignore[no-untyped-def]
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
        return session.url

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

    def set_default_from_setup_intent(self, customer_id, setup_intent_id):  # type: ignore[no-untyped-def]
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


class DisabledGateway:
    """Used when ``STRIPE_SECRET_KEY`` is empty: every call is a clear 502."""

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)

        def unavailable(*args: Any, **kwargs: Any) -> Any:
            raise ExternalServiceError("Stripe is not configured")

        return unavailable

    def verify_event(self, payload: bytes, signature: str | None) -> dict[str, Any]:
        raise InvalidSignature("Stripe is not configured")

    @property
    def configured(self) -> bool:
        return False


def build_gateway() -> Any:
    if settings.stripe_secret_key:
        return StripeGateway(settings.stripe_secret_key, settings.stripe_webhook_secret)
    return DisabledGateway()
