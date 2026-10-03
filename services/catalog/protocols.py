"""Catalog storage protocol (ISP / DIP)."""
from __future__ import annotations

import uuid
from typing import Any, Protocol

from services.pagination import DEFAULT_LIMIT


class ServiceStore(Protocol):
    def add(
        self,
        service_id: uuid.UUID,
        organization_id: uuid.UUID,
        name: str,
        duration_minutes: int,
        cost: float,
        currency: str,
    ) -> dict: ...
    def get(self, item_id: uuid.UUID, include_deleted: bool = False) -> dict | None: ...
    def update(self, item_id: uuid.UUID, changes: dict[str, Any]) -> dict | None: ...
    def soft_delete(self, item_id: uuid.UUID) -> dict | None: ...
    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
        active: bool | None = None,
        q: str | None = None,
    ) -> tuple[list[dict], str | None]: ...
