"""Values returned by the review repository."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from services.shared.base_record import BaseRecord


@dataclass(frozen=True, kw_only=True)
class ReviewRecord(BaseRecord):
    id: uuid.UUID
    organization_id: uuid.UUID
    booking_id: uuid.UUID
    customer_id: uuid.UUID
    personnel_id: uuid.UUID
    rating: int
    comment: str | None
    status: str
    #: The customer's first name (public listings only).
    author: str | None
    created_at: datetime


@dataclass(frozen=True, kw_only=True)
class NewReview:
    id: uuid.UUID
    organization_id: uuid.UUID
    booking_id: uuid.UUID
    customer_id: uuid.UUID
    personnel_id: uuid.UUID
    rating: int
    comment: str | None
