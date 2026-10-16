"""Stripe events that mirror the business subscription and its invoices."""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from services.payments.money import money
from services.payments.ports import PaymentGateway
from services.payments.webhooks_base import StripeEventConsumer

from .records import SubscriptionRecord
from .repository import AbstractBillingRepository
from .stripe_status import STRIPE_STATUS, from_ts

SUBSCRIPTION_EVENTS = (
    "customer.subscription.created",
    "customer.subscription.updated",
    "customer.subscription.deleted",
)
INVOICE_EVENTS = (
    "invoice.created",
    "invoice.finalized",
    "invoice.updated",
    "invoice.paid",
    "invoice.payment_failed",
)
SETUP_COMPLETED = "checkout.session.completed"


class BillingWebhookConsumer(StripeEventConsumer):
    event_types = (*SUBSCRIPTION_EVENTS, *INVOICE_EVENTS, SETUP_COMPLETED)

    def __init__(self, store: AbstractBillingRepository, gateway: PaymentGateway) -> None:
        self._store = store
        self._gateway = gateway

    def consume(self, event_type: str, obj: dict[str, Any]) -> None:
        if event_type in SUBSCRIPTION_EVENTS:
            self._subscription_event(obj)
        elif event_type in INVOICE_EVENTS:
            self._invoice_event(event_type, obj)
        else:
            self._setup_completed(obj)

    # --- customer.subscription.* ---------------------------------------
    def _subscription_event(self, obj: dict[str, Any]) -> None:
        if (obj.get("metadata") or {}).get("kind") == "ai":
            return  # a customer's AI subscription, not the business one
        sub = self._store.find_subscription(
            stripe_subscription_id=obj.get("id"), stripe_customer_id=obj.get("customer")
        )
        if sub is not None:
            self._store.update_subscription(sub.organization_id, **_subscription_fields(sub, obj))

    # --- invoice.* -------------------------------------------------------
    def _invoice_event(self, event_type: str, obj: dict[str, Any]) -> None:
        sub = self._store.find_subscription(stripe_customer_id=obj.get("customer"))
        if sub is None:
            return  # not a business invoice (e.g. a customer's AI subscription)
        status = "paid" if event_type == "invoice.paid" else obj.get("status") or "open"
        self._store.upsert_invoice(**_invoice_fields(sub, obj, status))
        if event_type == "invoice.paid":
            self._store.update_subscription(
                sub.organization_id,
                status="active" if sub.status != "canceled" else "canceled",
                past_due_since=None,
            )
        elif event_type == "invoice.payment_failed":
            since = sub.past_due_since or from_ts(obj.get("due_date")) or datetime.now(UTC)
            self._store.update_subscription(
                sub.organization_id, status="past_due", past_due_since=since
            )

    # --- checkout.session.completed ------------------------------------
    def _setup_completed(self, session: dict[str, Any]) -> None:
        """Checkout (setup) finished: make the new card the default for invoices."""
        meta = session.get("metadata") or {}
        if meta.get("kind") != "business_payment_method":
            return
        if session.get("customer") and session.get("setup_intent"):
            self._gateway.set_default_from_setup_intent(
                session["customer"], session["setup_intent"]
            )


def _subscription_fields(sub: SubscriptionRecord, obj: dict[str, Any]) -> dict[str, Any]:
    status = STRIPE_STATUS.get(obj.get("status", ""), sub.status)
    fields: dict[str, Any] = {
        "status": status,
        "stripe_subscription_id": obj.get("id") or sub.stripe_subscription_id,
    }
    period_end = _period_end(obj)
    if period_end:
        fields["current_period_end"] = from_ts(period_end)
    if obj.get("trial_end"):
        fields["trial_end"] = from_ts(obj["trial_end"])
    if status in ("trialing", "active"):
        fields["past_due_since"] = None
    elif status in ("past_due", "unpaid") and sub.past_due_since is None:
        fields["past_due_since"] = datetime.now(UTC)
    return fields


def _period_end(obj: dict[str, Any]) -> int | None:
    period_end = obj.get("current_period_end")
    if period_end is None:
        items = (obj.get("items") or {}).get("data") or []
        period_end = items[0].get("current_period_end") if items else None
    return period_end


def _invoice_fields(sub: SubscriptionRecord, obj: dict[str, Any], status: str) -> dict[str, Any]:
    total = money(Decimal(obj.get("amount_due", obj.get("total", 0))) / 100)
    return {
        "organization_id": sub.organization_id,
        "stripe_invoice_id": obj["id"],
        "billing_period": _billing_period(obj),
        "base_amount": total,
        "total_amount": total,
        "currency": str(obj.get("currency", "usd")).upper(),
        "status": status,
        "due_date": from_ts(obj.get("due_date")),
        "paid_at": _paid_at(obj, status),
        "hosted_invoice_url": obj.get("hosted_invoice_url"),
    }


def _billing_period(obj: dict[str, Any]) -> str:
    if not (obj.get("period_start") and obj.get("period_end")):
        return ""
    return f"{from_ts(obj['period_start']):%Y-%m-%d}/{from_ts(obj['period_end']):%Y-%m-%d}"


def _paid_at(obj: dict[str, Any], status: str) -> datetime | None:
    paid_at = (obj.get("status_transitions") or {}).get("paid_at")
    if paid_at:
        return from_ts(paid_at)
    return datetime.now(UTC) if status == "paid" else None
