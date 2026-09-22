"""Notification storage protocol (ISP / DIP)."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Protocol

from services.pagination import DEFAULT_LIMIT


class NotificationStore(Protocol):
    def add(
        self,
        notification_id: uuid.UUID,
        organization_id: uuid.UUID,
        booking_id: uuid.UUID,
        kind: str,
        occurred_at: datetime,
    ) -> dict: ...

    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]: ...
