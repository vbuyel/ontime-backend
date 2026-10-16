"""Outbox relay: reliable, at-least-once delivery of domain events to handlers."""
from __future__ import annotations

from datetime import timedelta

from services.logging import get_logger
from services.outbox.base import AbstractOutboxRelay
from services.shared.events import EventBus
from services.shared.retry import BatchResult, RetryPolicy

from .repository import AbstractOutboxRepository

log = get_logger(__name__)


class OutboxRelay(AbstractOutboxRelay):
    """Reads ``domain_outbox`` and runs the subscribed handlers.

    Events are written in the same transaction as the state change, so none is lost;
    delivery happens here, outside any request, so a failing handler can never turn a
    successful request into a 500. Failed events are retried with exponential
    back-off and dead-lettered after ``max_attempts``.
    """

    def __init__(
        self,
        store: AbstractOutboxRepository,
        bus: EventBus,
        *,
        batch_size: int = 100,
        max_attempts: int = 8,
        retention: timedelta = timedelta(days=30),
    ) -> None:
        self._store = store
        self._bus = bus
        self._batch_size = batch_size
        self._max_attempts = max_attempts
        self._retention = retention

    def run_once(self) -> BatchResult:
        """Process one batch of due events."""
        policy = RetryPolicy(limit=self._batch_size, max_attempts=self._max_attempts)
        result = self._store.process_pending(self._bus.dispatch, policy)
        if result.total:
            log.info(
                "outbox.batch",
                delivered=result.done,
                retried=result.retried,
                dead=result.dead,
            )
        return result

    def drain(self, max_batches: int = 1000) -> BatchResult:
        """Keep going until nothing is due (events waiting for a back-off stay put)."""
        done = retried = dead = 0
        for _ in range(max_batches):
            result = self.run_once()
            done += result.done
            retried += result.retried
            dead += result.dead
            if result.total < self._batch_size:
                break
        return BatchResult(done=done, retried=retried, dead=dead)

    def purge(self) -> int:
        """Retention: drop delivered events older than the retention window."""
        purged = self._store.purge_published(self._retention)
        if purged:
            log.info("outbox.purged", count=purged)
        return purged
