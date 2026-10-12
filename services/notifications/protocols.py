"""Notification storage protocol (ISP / DIP)."""
from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Protocol

from services.pagination import DEFAULT_LIMIT
from services.shared.retry import BatchResult


class NotificationStore(Protocol):
    def add(
        self,
        notification_id: uuid.UUID,
        organization_id: uuid.UUID | None,
        booking_id: uuid.UUID | None,
        kind: str,
        *,
        channel: str = "internal",
        status: str = "sent",
        recipient: str | None = None,
        template: str | None = None,
        payload: dict | None = None,
        dedupe_key: str | None = None,
    ) -> dict | None:
        """Insert a row. Returns ``None`` if ``dedupe_key`` already exists."""
        ...

    def exists_dedupe_key(self, dedupe_key: str) -> bool: ...

    def dispatch_queued(
        self,
        send: Callable[[dict], None],
        *,
        limit: int,
        max_attempts: int,
        backoff: Callable[[int], timedelta],
        channel: str = "email",
    ) -> BatchResult: ...

    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]: ...
