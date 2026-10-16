"""Integration domain models."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class CalendarEvent(BaseModel):
    id: str
    booking_id: str
    organization_id: str | None
    action: str
    synced_at: datetime
