"""Notification storage contract (abstract repository)."""
from __future__ import annotations

import uuid
from abc import abstractmethod
from collections.abc import Callable

from services.notifications.records import NewNotification, NotificationRecord, QueuedMessageRecord
from services.pagination import DEFAULT_LIMIT
from services.shared.base_repository import BaseRepository
from services.shared.retry import BatchResult, RetryPolicy


class AbstractNotificationRepository(BaseRepository):
    """Notification storage.

    Implemented by ``database.repositories.notification.SqlNotificationRepository``.
    """

    @abstractmethod
    def add(self, new: NewNotification) -> NotificationRecord | None:
        """Insert a row; ``None`` when ``dedupe_key`` already exists (idempotent enqueue)."""

    @abstractmethod
    def exists_dedupe_key(self, dedupe_key: str) -> bool:
        ...

    @abstractmethod
    def dispatch_queued(
        self,
        send: Callable[[QueuedMessageRecord], None],
        policy: RetryPolicy,
        channel: str = "email",
    ) -> BatchResult:
        """Send up to ``policy.limit`` due messages of *channel*; ``send`` raises on failure."""

    @abstractmethod
    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[NotificationRecord], str | None]:
        ...
