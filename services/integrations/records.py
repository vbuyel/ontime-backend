"""Values returned by the calendar-sync and Google token repositories."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from services.shared.base_record import BaseRecord


@dataclass(frozen=True, kw_only=True)
class CalendarSyncRecord(BaseRecord):
    id: uuid.UUID
    booking_id: uuid.UUID
    organization_id: uuid.UUID
    action: str
    synced_at: datetime


@dataclass(frozen=True, kw_only=True)
class GoogleTokenRecord(BaseRecord):
    id: uuid.UUID
    user_id: uuid.UUID
    organization_id: uuid.UUID
    personnel_id: uuid.UUID | None
    access_token_encrypted: str
    refresh_token_encrypted: str
    expires_at: datetime
    scopes: str
    revoked_at: datetime | None


@dataclass(frozen=True, kw_only=True)
class GoogleUserRecord(BaseRecord):
    id: uuid.UUID
    email: str
    role: str
    organization_id: uuid.UUID | None
    personnel_id: uuid.UUID | None
