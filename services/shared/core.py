from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, TypeVar

from fastapi import HTTPException


@dataclass(frozen=True)
class DomainEvent:
    name: str
    data: dict[str, Any]
    occurred_at: datetime


EventHandler = Callable[[DomainEvent], None]
T = TypeVar("T")


class EventBus:
    def __init__(self) -> None:
        self._handlers: dict[str, list[EventHandler]] = defaultdict(list)

    def subscribe(self, event_name: str, handler: EventHandler) -> None:
        self._handlers[event_name].append(handler)

    def publish(self, name: str, **data: Any) -> None:
        event = DomainEvent(name, data, datetime.now(timezone.utc))
        for handler in self._handlers[name]:
            handler(event)


def require(items: dict[str, T], item_id: str, name: str) -> T:
    item = items.get(item_id)
    if item is None:
        raise HTTPException(404, f"{name} not found")
    return item
