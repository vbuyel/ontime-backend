"""Shared domain event primitives and the handler registry used by the outbox relay."""
from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from services.shared.base_event_handler import EventHandlingService


@dataclass(frozen=True)
class DomainEvent:
    """A fact that happened in the domain.

    ``id`` is the ``domain_outbox`` row id: stable across redeliveries, so handlers
    use it as their idempotency key. It is ``None`` only for events built by hand
    (e.g. in unit tests).
    """

    name: str
    data: dict[str, Any]
    occurred_at: datetime
    id: str | None = None


EventHandler = Callable[[DomainEvent], None]


def event_key(event: DomainEvent) -> uuid.UUID:
    """Idempotency key of a delivery: the outbox id (a fresh UUID for hand-built events)."""
    return uuid.UUID(event.id) if event.id else uuid.uuid4()


class EventDeliveryError(Exception):
    """One or more handlers failed; the event must be redelivered."""

    def __init__(self, event: DomainEvent, failures: list[tuple[str, Exception]]) -> None:
        self.event = event
        self.failures = failures
        summary = "; ".join(f"{name}: {type(exc).__name__}: {exc}" for name, exc in failures)
        super().__init__(f"{len(failures)} handler(s) failed for '{event.name}': {summary}")


class EventBus:
    """Maps event names to handlers.

    Delivery is driven exclusively by the outbox relay (``workers``), never inline
    in a request. Handlers MUST be idempotent: an event is redelivered to *all* its
    handlers when any one of them fails, so ``event.id`` is the dedupe key.
    """

    def __init__(self) -> None:
        self._handlers: dict[str, list[EventHandler]] = defaultdict(list)

    def register(self, handler: EventHandlingService) -> None:
        """Subscribe *handler* to every event it declares in ``handler.events``."""
        for event_name in handler.events:
            self.subscribe(event_name, handler.handle)

    def subscribe(self, event_name: str, handler: EventHandler) -> None:
        self._handlers[event_name].append(handler)

    def dispatch(self, event: DomainEvent) -> None:
        """Run every handler; a failing handler does not stop the others."""
        failures: list[tuple[str, Exception]] = []
        for handler in self._handlers.get(event.name, ()):
            try:
                handler(event)
            except Exception as exc:
                failures.append((getattr(handler, "__qualname__", repr(handler)), exc))
        if failures:
            raise EventDeliveryError(event, failures)
