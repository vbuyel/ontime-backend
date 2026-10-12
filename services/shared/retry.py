"""Retry policy shared by every at-least-once queue (outbox, e-mail, Telegram)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from core.privacy import scrub_secrets

BACKOFF_BASE = timedelta(seconds=10)
BACKOFF_CAP = timedelta(hours=1)


def exponential_backoff(
    attempts: int, base: timedelta = BACKOFF_BASE, cap: timedelta = BACKOFF_CAP
) -> timedelta:
    """Delay before the next try after *attempts* failures: base, 2*base, 4*base ... <= cap."""
    exponent = max(attempts - 1, 0)
    # Cap the exponent first so huge attempt counts cannot overflow timedelta.
    return min(base * (2 ** min(exponent, 20)), cap)


class PermanentDeliveryError(Exception):
    """Retrying cannot help (e.g. the recipient blocked the bot): fail the item at once."""


def truncate_error(exc: BaseException, limit: int = 1000) -> str:
    """Short error text for a ``last_error`` column or a log line, credentials removed."""
    return scrub_secrets(f"{type(exc).__name__}: {exc}")[:limit]


@dataclass(frozen=True)
class BatchResult:
    """Outcome of one queue pass."""

    done: int = 0  # delivered / sent
    retried: int = 0  # failed, will be tried again after a back-off
    dead: int = 0  # failed for good (dead-letter)

    @property
    def total(self) -> int:
        return self.done + self.retried + self.dead
