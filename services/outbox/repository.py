"""Outbox storage contract (abstract repository)."""
from __future__ import annotations

from abc import abstractmethod
from collections.abc import Callable
from datetime import timedelta

from services.shared.base_repository import BaseRepository
from services.shared.events import DomainEvent
from services.shared.retry import BatchResult, RetryPolicy


class AbstractOutboxRepository(BaseRepository):
    """Outbox storage. Implemented by ``database.repositories.outbox.SqlOutboxRepository``."""

    @abstractmethod
    def process_pending(
        self, deliver: Callable[[DomainEvent], None], policy: RetryPolicy
    ) -> BatchResult:
        """Deliver up to ``policy.limit`` due events, oldest first (see ``RetryingDelivery``)."""

    @abstractmethod
    def purge_published(self, older_than: timedelta) -> int:
        """Delete delivered events older than *older_than* (retention)."""
