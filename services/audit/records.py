"""Values returned by the audit repository."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from services.shared.base_record import BaseRecord


@dataclass(frozen=True, kw_only=True)
class AuditRecord(BaseRecord):
    id: uuid.UUID
    event: str
    data: dict[str, Any]
    occurred_at: datetime
    organization_id: uuid.UUID | None
