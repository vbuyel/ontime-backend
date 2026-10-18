"""Values of the slot-watch repository."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from services.shared.base_record import BaseRecord


@dataclass(frozen=True, kw_only=True)
class SlotWatchRecord(BaseRecord):
    id: uuid.UUID
    organization_id: uuid.UUID
    customer_id: uuid.UUID
    service_id: uuid.UUID
    personnel_id: uuid.UUID | None
    window_start: datetime
    window_end: datetime
    status: str
    created_at: datetime
    notified_at: datetime | None


@dataclass(frozen=True, kw_only=True)
class NewSlotWatch:
    id: uuid.UUID
    organization_id: uuid.UUID
    customer_id: uuid.UUID
    service_id: uuid.UUID
    personnel_id: uuid.UUID | None
    window_start: datetime
    window_end: datetime
