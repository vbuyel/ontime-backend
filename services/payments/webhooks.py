"""Stripe webhook intake and processing.

Intake (``receive``) only verifies the signature and stores the event together with an
outbox row — one transaction, so a crash can neither lose nor duplicate it. Processing
(``handle``) runs in the worker via the outbox relay and is idempotent: it is skipped
once ``stripe_events.processed_at`` is set, and every reaction is itself idempotent.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence

from services.logging import get_logger
from services.shared.events import DomainEvent

from .ports import PaymentGateway
from .repository import AbstractPaymentRepository
from .webhooks_base import AbstractStripeWebhookService, StripeEventConsumer

log = get_logger(__name__)


class StripeWebhookService(AbstractStripeWebhookService):
    events = ("stripe.event",)

    def __init__(
        self,
        store: AbstractPaymentRepository,
        gateway: PaymentGateway,
        consumers: Sequence[StripeEventConsumer],
    ) -> None:
        self._store = store
        self._gateway = gateway
        self._routes: dict[str, list[StripeEventConsumer]] = defaultdict(list)
        for consumer in consumers:
            for event_type in consumer.event_types:
                self._routes[event_type].append(consumer)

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
        if stored is None or stored.processed_at is not None:
            return
        obj = ((stored.payload.get("data") or {}).get("object")) or {}
        consumers = self._routes.get(stored.type, [])
        if not consumers:
            log.debug("stripe.event_ignored", type=stored.type)
        for consumer in consumers:
            consumer.consume(stored.type, obj)
        self._store.mark_event_processed(stored.id)
