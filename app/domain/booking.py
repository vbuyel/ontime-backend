"""Values passed between booking, calendars, workflows and the AI administrator."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class ClientData:
    name: str
    phone: str  # +E.164
    email: str | None = None


@dataclass(frozen=True)
class Slot:
    staff_id: int
    starts_at: datetime


@dataclass(frozen=True)
class RecordData:
    """A record as events carry it: a cancelled one is already gone from the database."""

    id: int
    starts_at: datetime
    ends_at: datetime
    staff_id: int
    staff_name: str
    service_id: int
    service_title: str
    client: ClientData
    confirm_by: datetime | None = None  # a record not confirmed yet is declined at this moment
