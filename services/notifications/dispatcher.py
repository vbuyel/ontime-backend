"""Worker side: send queued messages, one independent batch per channel.

A Telegram outage never delays e-mail, and the other way round.
"""
from __future__ import annotations

from collections.abc import Sequence

from core.config import settings
from services.logging import get_logger
from services.shared.retry import BatchResult, RetryPolicy

from .base import AbstractNotificationDispatcher, NotificationChannel
from .repository import AbstractNotificationRepository

log = get_logger(__name__)


class NotificationDispatcher(AbstractNotificationDispatcher):
    def __init__(
        self,
        store: AbstractNotificationRepository,
        channels: Sequence[NotificationChannel],
        *,
        batch_size: int | None = None,
        max_attempts: int | None = None,
    ) -> None:
        self._store = store
        self._channels = list(channels)
        self._batch_size = batch_size or settings.email_batch_size
        self._max_attempts = max_attempts or settings.email_max_attempts

    def deliver_pending(self) -> BatchResult:
        total = BatchResult()
        for channel in self._channels:
            total = total + self._deliver(channel)
        return total

    def _deliver(self, channel: NotificationChannel) -> BatchResult:
        policy = RetryPolicy(limit=self._batch_size, max_attempts=self._max_attempts)
        result = self._store.dispatch_queued(channel.send, policy, channel=channel.name)
        if result.total:
            log.info(
                "notification.batch",
                channel=channel.name,
                sent=result.done,
                retried=result.retried,
                failed=result.dead,
            )
        return result
