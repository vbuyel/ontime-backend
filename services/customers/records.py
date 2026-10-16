"""Values returned by the customer repository."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from services.shared.base_record import BaseRecord


@dataclass(frozen=True, kw_only=True)
class CustomerRecord(BaseRecord):
    id: uuid.UUID
    first_name: str
    last_name: str
    phone: str
    #: ``None`` when the organization may not see the contact.
    email: str | None
    created_at: datetime
