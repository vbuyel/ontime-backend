"""Review storage protocol (ISP / DIP)."""
from __future__ import annotations

import uuid
from typing import Protocol

from services.pagination import DEFAULT_LIMIT


class ReviewStore(Protocol):
    def add(
        self,
        review_id: uuid.UUID,
        organization_id: uuid.UUID,
        booking_id: uuid.UUID,
        customer_id: uuid.UUID,
        personnel_id: uuid.UUID,
        rating: int,
        comment: str | None,
    ) -> dict: ...
    def get(self, review_id: uuid.UUID) -> dict | None: ...
    def set_status(self, review_id: uuid.UUID, status: str) -> dict | None: ...
    def list_for_personnel(
        self,
        personnel_id: uuid.UUID,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]: ...
