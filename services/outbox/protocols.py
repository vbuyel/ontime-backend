"""Outbox storage protocol (ISP / DIP)."""
from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Protocol

from services.shared.events import DomainEvent
from services.shared.retry import BatchResult


class OutboxStore(Protocol):
    def process_pending(
        self,
        deliver: Callable[[DomainEvent], None],
        *,
        limit: int,
        max_attempts: int,
        backoff: Callable[[int], timedelta],
    ) -> BatchResult: ...

    def purge_published(self, older_than: timedelta) -> int: ...
