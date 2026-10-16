"""Values returned by the organization repository."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal

from services.shared.base_record import BaseRecord


@dataclass(frozen=True, kw_only=True)
class OrganizationRecord(BaseRecord):
    id: uuid.UUID
    name: str
    timezone: str
    slot_step_minutes: int
    min_lead_minutes: int
    address: dict[str, Any] | None
    legal_form: Literal["individual", "legal_entity"] | None
    unp: str | None
    legal_address: dict[str, Any] | None
    registration_date: date | None
    created_at: datetime
