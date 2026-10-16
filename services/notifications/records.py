"""Values returned by the notification repository."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from services.shared.base_record import BaseRecord


@dataclass(frozen=True, kw_only=True)
class NotificationRecord(BaseRecord):
    id: uuid.UUID
    booking_id: uuid.UUID | None
    organization_id: uuid.UUID | None
    kind: str
    channel: str
    status: str
    created_at: datetime


@dataclass(frozen=True, kw_only=True)
class QueuedMessageRecord(BaseRecord):
    """A queued e-mail / Telegram message handed to the sender by ``dispatch_queued``."""

    id: uuid.UUID
    channel: str
    kind: str
    recipient: str | None
    template: str | None
    payload: dict[str, Any]


@dataclass(frozen=True, kw_only=True)
class NewNotification:
    """A row to insert: an ``internal`` log entry or a queued e-mail / Telegram message."""

    id: uuid.UUID
    organization_id: uuid.UUID | None
    booking_id: uuid.UUID | None
    kind: str
    channel: str = "internal"
    status: str = "sent"
    recipient: str | None = None
    template: str | None = None
    payload: dict[str, Any] | None = None
    dedupe_key: str | None = None
