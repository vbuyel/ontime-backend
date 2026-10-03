"""Availability domain models."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Protocol

from pydantic import BaseModel


class Slot(BaseModel):
    personnel_id: str
    start: datetime
    end: datetime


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
