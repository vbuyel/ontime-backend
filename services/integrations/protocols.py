"""Integration storage protocol (ISP / DIP)."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Protocol

from services.pagination import DEFAULT_LIMIT


class CalendarSyncStore(Protocol):
    def add(
        self,
        sync_id: uuid.UUID,
        booking_id: uuid.UUID,
        organization_id: uuid.UUID,
        action: str,
        synced_at: datetime,
    ) -> dict: ...

    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]: ...
