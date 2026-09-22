"""Customer storage protocol (ISP / DIP)."""
from __future__ import annotations

import uuid
from typing import Protocol

from services.pagination import DEFAULT_LIMIT


class CustomerStore(Protocol):
    def add(
        self,
        customer_id: uuid.UUID,
        first_name: str,
        last_name: str,
        phone: str,
        email: str | None,
    ) -> dict: ...
    def get(self, item_id: uuid.UUID) -> dict | None: ...
    def list_all(
        self,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]: ...
