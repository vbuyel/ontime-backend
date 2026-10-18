"""Slot-watch models: "tell me when this busy time becomes free"."""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel

from services.shared.types import UUIDStr


class WatchStatus(StrEnum):
    ACTIVE = "active"
    NOTIFIED = "notified"  # a matching slot was free and the client was told
    CANCELLED = "cancelled"  # the client withdrew
    EXPIRED = "expired"  # the window passed, or the service is gone


class SlotWatchCreate(BaseModel):
    """The date and time the client wants. A single slot is ``window_start == window_end``."""

    service_id: UUIDStr
    personnel_id: UUIDStr | None = None
    window_start: datetime
    window_end: datetime


class SlotWatch(BaseModel):
    id: str
    service_id: str
    personnel_id: str | None = None
    window_start: datetime
    window_end: datetime
    status: WatchStatus
    created_at: datetime
    notified_at: datetime | None = None
