"""Shared domain event and in-memory event bus primitives."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


@dataclass(frozen=True)
class DomainEvent:
    name: str
    data: dict[str, Any]
    occurred_at: datetime


EventHandler = Callable[[DomainEvent], None]


class EventBus:
    def __init__(self) -> None:
        self._handlers: dict[str, list[EventHandler]] = defaultdict(list)

    def subscribe(self, event_name: str, handler: EventHandler) -> None:
        self._handlers[event_name].append(handler)

    def publish(self, name: str, **data: Any) -> None:
        event = DomainEvent(name, data, datetime.now(timezone.utc))
        for handler in self._handlers[name]:
            handler(event)
