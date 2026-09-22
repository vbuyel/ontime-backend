"""Audit storage protocol (ISP / DIP)."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Protocol

from services.pagination import DEFAULT_LIMIT


class AuditStore(Protocol):
    def add(
        self,
        entry_id: uuid.UUID,
        event_name: str,
        data: dict,
        occurred_at: datetime,
        organization_id: uuid.UUID | None,
    ) -> dict: ...

    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]: ...
