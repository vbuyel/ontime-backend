"""Outbox relay service contract (abstract base class)."""
from __future__ import annotations

from abc import abstractmethod

from services.shared.base_service import BaseService
from services.shared.retry import BatchResult


class AbstractOutboxRelay(BaseService):
    """Outbox relay use cases. Implemented by ``services.outbox.service.OutboxRelay``."""

    @abstractmethod
    def run_once(self) -> BatchResult:
        """Process one batch of due events."""

    @abstractmethod
    def drain(self, max_batches: int = 1000) -> BatchResult:
        """Keep going until nothing is due (events waiting for a back-off stay put)."""

    @abstractmethod
    def purge(self) -> int:
        """Retention: drop delivered events older than the retention window."""
