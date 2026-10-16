"""Slot arithmetic: one master's free slots on one organization-local day.

Wall-clock rules (working hours, "which day is it") use the organization's timezone;
slots are computed and compared in UTC so DST transitions never produce duplicate or
missing slots.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from services.personnel.models import Personnel

from .models import Slot
from .ports import Interval


@dataclass(frozen=True)
class DayWindow:
    """An organization-local day and its UTC bounds."""

    day: date
    tz: ZoneInfo
    start: datetime
    end: datetime

    @classmethod
    def of(cls, day: date, tz: ZoneInfo) -> DayWindow:
        start = datetime.combine(day, time.min, tz).astimezone(UTC)
        end = datetime.combine(day + timedelta(days=1), time.min, tz).astimezone(UTC)
        return cls(day, tz, start, end)

    def at(self, clock_time: time) -> datetime:
        """*clock_time* of this day in the organization's timezone, as UTC."""
        return datetime.combine(self.day, clock_time, self.tz).astimezone(UTC)


@dataclass(frozen=True)
class SlotGrid:
    """Slots of ``length`` every ``step``, none earlier than ``earliest``."""

    length: timedelta
    step: timedelta
    earliest: datetime

    def slots(self, master: Personnel, window: DayWindow, busy: list[Interval]) -> list[Slot]:
        current = window.at(master.work_start)
        work_end = window.at(master.work_end)
        found: list[Slot] = []
        while current + self.length <= work_end:
            end = current + self.length
            if current >= self.earliest and not _overlaps_any(current, end, busy):
                found.append(_slot(master.id, current, end, window.tz))
            current += self.step
        return found


def _overlaps_any(start: datetime, end: datetime, busy: list[Interval]) -> bool:
    return any(b_start < end and b_end > start for b_start, b_end in busy)


def _slot(personnel_id: str, start: datetime, end: datetime, tz: ZoneInfo) -> Slot:
    return Slot(personnel_id=personnel_id, start=start.astimezone(tz), end=end.astimezone(tz))
