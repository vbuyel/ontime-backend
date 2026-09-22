"""Catalog storage protocol (ISP / DIP)."""
from __future__ import annotations

import uuid
from typing import Protocol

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
    def get(self, item_id: uuid.UUID) -> dict | None: ...
    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]: ...
