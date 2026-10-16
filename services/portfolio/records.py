"""Values returned by the portfolio repository."""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from services.shared.base_record import BaseRecord


@dataclass(frozen=True, kw_only=True)
class PortfolioItemRecord(BaseRecord):
    id: uuid.UUID
    personnel_id: uuid.UUID
    storage_key: str
    description: str
    position: int
