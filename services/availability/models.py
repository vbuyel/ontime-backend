"""Availability domain models."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from pydantic import BaseModel


class Slot(BaseModel):
    personnel_id: str
    start: datetime
    end: datetime


IsOccupied = Callable[[str, datetime, datetime], bool]
GetOccupiedIntervals = Callable[
    [list[str], datetime, datetime],
    dict[str, list[tuple[datetime, datetime]]],
]
