"""Notification domain models."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class Notification(BaseModel):
    id: str
    booking_id: str
    organization_id: str | None
    kind: str
    created_at: datetime
