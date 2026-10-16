"""Stripe webhook contracts: the intake service and the event consumers."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from services.shared.base_event_handler import EventHandlingService


class AbstractStripeWebhookService(EventHandlingService):
    """Stripe webhook use cases.

    Implemented by ``services.payments.webhooks.StripeWebhookService``.
    """

    @abstractmethod
    def receive(self, payload: bytes, signature: str | None) -> bool:
        """Verify and store. Raises ``InvalidSignature``; ``False`` = duplicate delivery."""


class StripeEventConsumer(ABC):
    """Reacts to some Stripe event types. Register a new consumer to support a new event:
    the webhook service itself never changes (OCP)."""

    #: Stripe event types this consumer wants, e.g. ``("invoice.paid",)``.
    event_types: tuple[str, ...]

    @abstractmethod
    def consume(self, event_type: str, obj: dict[str, Any]) -> None:
        """Handle ``data.object`` of one event. Must be idempotent (Stripe retries)."""
