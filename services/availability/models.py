"""Availability domain models."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from pydantic import BaseModel


class Slot(BaseModel):
    personnel_id: str
    start: datetime
    end: datetime


class CalendarUnavailable(Exception):
    """The master's calendar is connected, but its busy time could not be read."""


Clock = Callable[[], datetime]
