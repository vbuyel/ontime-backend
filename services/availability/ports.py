"""Ports of the availability domain: where busy time comes from."""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from zoneinfo import ZoneInfo

Interval = tuple[datetime, datetime]


class AbstractOccupancy(ABC):
    """Live booking windows (``confirmed`` and unexpired ``held``)."""

    @abstractmethod
    def occupied(
        self,
        personnel_ids: list[str],
        start: datetime,
        end: datetime,
        exclude_booking_id: str | None = None,
    ) -> dict[str, list[Interval]]:
        """Windows per master overlapping ``[start, end)``, in one round trip."""


class AbstractExternalCalendar(ABC):
    """Busy windows from a master's own calendar (e.g. Google)."""

    @abstractmethod
    def busy(
        self, personnel_id: str, start: datetime, end: datetime, tz: ZoneInfo
    ) -> list[Interval] | None:
        """``None`` when no calendar is connected; raises ``CalendarUnavailable`` when it
        is connected but cannot be read."""


class NoExternalCalendar(AbstractExternalCalendar):
    """Null object: no master has an external calendar."""

    def busy(
        self, personnel_id: str, start: datetime, end: datetime, tz: ZoneInfo
    ) -> list[Interval] | None:
        return None
