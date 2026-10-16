"""Audit domain models."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel


class AuditEntry(BaseModel):
    id: str
    event: str
    data: dict[str, Any]
    occurred_at: datetime
    organization_id: str | None
