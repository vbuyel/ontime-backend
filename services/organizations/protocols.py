"""Organization storage protocol (ISP / DIP)."""
from __future__ import annotations

import uuid
from typing import Protocol, runtime_checkable

from services.pagination import DEFAULT_LIMIT


@runtime_checkable
class OrganizationStore(Protocol):
    def add(self, organization_id: uuid.UUID, name: str, timezone_: str) -> dict: ...
    def get(self, item_id: uuid.UUID) -> dict | None: ...
    def update_settings(
        self,
        item_id: uuid.UUID,
        slot_step_minutes: int | None,
        min_lead_minutes: int | None,
    ) -> dict | None: ...
    def list_all(
        self,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]: ...
