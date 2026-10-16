"""The customer's AI subscription."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from core.config import settings
from services.exceptions import ConflictError, NotFoundError
from services.payments.ports import PaymentGateway
from services.payments.webhooks_base import StripeEventConsumer

from .base import AbstractAiSubscriptionService
from .repository import AbstractAiRepository

SUBSCRIPTION_EVENTS = (
    "customer.subscription.created",
    "customer.subscription.updated",
    "customer.subscription.deleted",
)


class AiSubscriptionService(AbstractAiSubscriptionService, StripeEventConsumer):
    event_types = SUBSCRIPTION_EVENTS

    def __init__(self, store: AbstractAiRepository, gateway: PaymentGateway) -> None:
        self._store = store
        self._gateway = gateway

    def subscription_checkout(self, customer_id: str) -> str:
        if not settings.stripe_ai_price_id:
            raise ConflictError("The AI subscription is not available")
        return self._gateway.create_subscription_checkout(
            customer_id=self._stripe_customer(customer_id),
            price_id=settings.stripe_ai_price_id,
            success_url=f"{settings.frontend_url}/ai?subscribed=1",
            cancel_url=f"{settings.frontend_url}/ai",
            metadata={"kind": "ai", "customer_id": customer_id},
        )

    def has_access(self, customer_id: uuid.UUID) -> bool:
        # The waiver exists so the flow can be tried before Stripe is configured; it can
        # never apply in production.
        if not settings.ai_subscription_required and not settings.is_production:
            return True
        return self._store.active_subscription(customer_id) is not None

    def consume(self, event_type: str, obj: dict[str, Any]) -> None:
        meta = obj.get("metadata") or {}
        if meta.get("kind") != "ai" or not meta.get("customer_id"):
            return  # the business subscription is mirrored by billing
        period_end = _period_end(obj)
        self._store.upsert_subscription(
            uuid.UUID(meta["customer_id"]),
            obj["id"],
            obj.get("status", "canceled"),
            datetime.fromtimestamp(period_end, UTC) if period_end else None,
        )

    def _stripe_customer(self, customer_id: str) -> str:
        pk = uuid.UUID(customer_id)
        info = self._store.customer_stripe(pk)
        if info is None:
            raise NotFoundError("Customer not found")
        if info.stripe_customer_id:
            return info.stripe_customer_id
        created = self._gateway.create_customer(
            email=info.email,
            name=info.name,
            metadata={"customer_id": customer_id},
            idempotency_key=f"customer:{customer_id}",
        )
        return self._store.set_customer_stripe_id(pk, created)


def _period_end(obj: dict[str, Any]) -> int | None:
    period_end = obj.get("current_period_end")
    if period_end is None:
        items = (obj.get("items") or {}).get("data") or []
        period_end = items[0].get("current_period_end") if items else None
    return period_end
