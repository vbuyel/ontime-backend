"""Template method shared by the at-least-once queues (outbox, e-mail, Telegram).

A pass claims due rows with ``FOR UPDATE SKIP LOCKED`` (concurrent workers stay
disjoint), hands each to a callback and records the outcome on the row: success,
a back-off before the next try, or the dead-letter state. A failure never rolls
back the batch.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any, Generic, TypeVar

from services.shared.retry import BatchResult, RetryPolicy, truncate_error

Row = TypeVar("Row", bound=Any)
_OUTCOMES = {
    "done": BatchResult(done=1),
    "retried": BatchResult(retried=1),
    "dead": BatchResult(dead=1),
}


class RetryingDelivery(ABC, Generic[Row]):
    def __init__(self, policy: RetryPolicy) -> None:
        self.policy = policy

    def run(self, rows: Sequence[Row], attempt: Callable[[Row], None]) -> BatchResult:
        result = BatchResult()
        for row in rows:
            result = result + _OUTCOMES[self._attempt(row, attempt)]
        return result

    def _attempt(self, row: Row, attempt: Callable[[Row], None]) -> str:
        now = datetime.now(UTC)
        try:
            attempt(row)
        except Exception as exc:
            row.attempts += 1
            row.last_error = self.describe(exc)
            if self.is_final(row, exc):
                self.mark_dead(row, now)
                return "dead"
            row.next_attempt_at = now + self.policy.backoff(row.attempts)
            self.log_retry(row)
            return "retried"
        self.mark_done(row, now)
        return "done"

    # --- hooks -----------------------------------------------------------
    def describe(self, exc: Exception) -> str:
        """The ``last_error`` text (credentials removed)."""
        return truncate_error(exc)

    def is_final(self, row: Row, exc: Exception) -> bool:
        return bool(row.attempts >= self.policy.max_attempts)

    @abstractmethod
    def mark_done(self, row: Row, now: datetime) -> None: ...

    @abstractmethod
    def mark_dead(self, row: Row, now: datetime) -> None:
        """Dead-letter the row (and raise the alert: an ERROR log line)."""

    @abstractmethod
    def log_retry(self, row: Row) -> None: ...
