"""Availability domain models."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Protocol
from zoneinfo import ZoneInfo

from pydantic import BaseModel


class Slot(BaseModel):
    personnel_id: str
    start: datetime
    end: datetime


class CalendarUnavailable(Exception):
    """The master's calendar is connected, but its busy time could not be read."""


class GetOccupiedIntervals(Protocol):
    """Batch lookup of live booking windows (``booking_id`` is ignored when given)."""

    def __call__(
        self,
        resource_ids: list[str],
        start: datetime,
        end: datetime,
        exclude_booking_id: str | None = None,
    ) -> dict[str, list[tuple[datetime, datetime]]]: ...


Clock = Callable[[], datetime]


class ExternalBusy(Protocol):
    """Busy windows from a master's own calendar.

    ``None`` means that master has no calendar connected. Raise
    ``CalendarUnavailable`` when it is connected but cannot be read.
    """

    def __call__(
        self,
        personnel_id: str,
        start: datetime,
        end: datetime,
        tz: ZoneInfo,
    ) -> list[tuple[datetime, datetime]] | None: ...
