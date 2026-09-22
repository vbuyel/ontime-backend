"""Personnel storage protocol (ISP / DIP)."""
from __future__ import annotations

import uuid
from datetime import date, time
from typing import Protocol

from services.pagination import DEFAULT_LIMIT


class PersonnelStore(Protocol):
    def add(
        self,
        personnel_id: uuid.UUID,
        organization_id: uuid.UUID,
        name: str,
        service_ids: set[uuid.UUID],
        work_start: time,
        work_end: time,
    ) -> dict: ...
    def get(self, item_id: uuid.UUID) -> dict | None: ...
    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]: ...
    def eligible(
        self, service_id: uuid.UUID, day: date | None = None
    ) -> list[dict]: ...
