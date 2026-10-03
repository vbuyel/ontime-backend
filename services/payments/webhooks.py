"""Stripe webhook intake and processing.

Intake (``receive``) only verifies the signature and stores the event together with an
outbox row — one transaction, so a crash can neither lose nor duplicate it. Processing
(``handle``) runs in the worker via the outbox relay and is idempotent: it is skipped
once ``stripe_events.processed_at`` is set, and every reaction is itself idempotent.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from services.logging import get_logger
from services.shared.events import DomainEvent

from .protocols import PaymentGateway, PaymentStore
from .service import PaymentService

log = get_logger(__name__)

Handler = Callable[[dict[str, Any]], None]


class StripeWebhookService:
    def __init__(
        self,
        store: PaymentStore,
        gateway: PaymentGateway,
        payments: PaymentService,
        billing: Any,
        ai: Any = None,
    ) -> None:
        self._store = store
        self._gateway = gateway
        self._ai = ai
        self._routes: dict[str, Handler] = {
            "payment_intent.succeeded": payments.on_payment_intent_succeeded,
            "payment_intent.payment_failed": payments.on_payment_intent_failed,
            "setup_intent.succeeded": payments.on_setup_intent_succeeded,
            "account.updated": billing.on_account_updated,
            "customer.subscription.created": self._subscription,
            "customer.subscription.updated": self._subscription,
            "customer.subscription.deleted": self._subscription,
            "invoice.created": lambda o: billing.on_invoice_event("invoice.created", o),
            "invoice.finalized": lambda o: billing.on_invoice_event("invoice.finalized", o),
            "invoice.updated": lambda o: billing.on_invoice_event("invoice.updated", o),
            "invoice.paid": lambda o: billing.on_invoice_event("invoice.paid", o),
            "invoice.payment_failed": lambda o: billing.on_invoice_event(
                "invoice.payment_failed", o
            ),
            "checkout.session.completed": billing.on_setup_completed,
        }
        self._billing = billing

    # --- intake (API process) ---
    def receive(self, payload: bytes, signature: str | None) -> bool:
        """Verify and store. Raises ``InvalidSignature``; ``False`` = duplicate delivery."""
        event = self._gateway.verify_event(payload, signature)
        return self._store.record_event(str(event["id"]), str(event["type"]), event)

    # --- processing (worker) ---
    def handle(self, event: DomainEvent) -> None:
        if event.name != "stripe.event":
            return
        stored = self._store.get_event(event.data["stripe_event_id"])
        if stored is None or stored["processed_at"] is not None:
            return
        obj = ((stored["payload"].get("data") or {}).get("object")) or {}
        route = self._routes.get(stored["type"])
        if route is None:
            log.debug("stripe.event_ignored", type=stored["type"])
        else:
            route(obj)
        self._store.mark_event_processed(stored["id"])

    def _subscription(self, obj: dict[str, Any]) -> None:
        if (obj.get("metadata") or {}).get("kind") == "ai" and self._ai is not None:
            self._ai.on_subscription_event(obj)
        else:
            self._billing.on_subscription_event(obj)
