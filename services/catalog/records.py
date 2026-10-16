"""Values returned by the catalog repository."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from services.shared.base_record import BaseRecord


@dataclass(frozen=True, kw_only=True)
class ServiceRecord(BaseRecord):
    id: uuid.UUID
    organization_id: uuid.UUID
    name: str
    duration_minutes: int
    cost: float
    currency: str
    version: int
    active: bool
    created_at: datetime


@dataclass(frozen=True, kw_only=True)
class NewService:
    id: uuid.UUID
    organization_id: uuid.UUID
    name: str
    duration_minutes: int
    cost: Decimal | float
    currency: str
