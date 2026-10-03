"""Organization storage protocol (ISP / DIP)."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from services.pagination import DEFAULT_LIMIT


@runtime_checkable
class OrganizationStore(Protocol):
    def add(self, organization_id: uuid.UUID, name: str, timezone_: str) -> dict: ...
    def get(self, item_id: uuid.UUID, include_deleted: bool = False) -> dict | None: ...
    def update(self, item_id: uuid.UUID, changes: dict[str, Any]) -> dict | None: ...
    def soft_delete(self, item_id: uuid.UUID, now: datetime) -> bool: ...
    def list_all(
        self,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]: ...
