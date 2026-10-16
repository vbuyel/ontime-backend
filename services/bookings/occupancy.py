"""Booking windows as seen by the availability calculation."""
from __future__ import annotations

import contextlib
import uuid
from datetime import datetime

from services.availability.ports import AbstractOccupancy, Interval

from .repository import AbstractBookingRepository


class BookingOccupancy(AbstractOccupancy):
    def __init__(self, store: AbstractBookingRepository) -> None:
        self._store = store

    def occupied(
        self,
        personnel_ids: list[str],
        start: datetime,
        end: datetime,
        exclude_booking_id: str | None = None,
    ) -> dict[str, list[Interval]]:
        ids = _valid_uuids(personnel_ids)
        if not ids:
            return {}
        exclude = uuid.UUID(exclude_booking_id) if exclude_booking_id else None
        raw = self._store.get_occupied_intervals(ids, start, end, exclude)
        return {str(pid): intervals for pid, intervals in raw.items()}


def _valid_uuids(values: list[str]) -> list[uuid.UUID]:
    ids: list[uuid.UUID] = []
    for value in values:
        with contextlib.suppress(ValueError):
            ids.append(uuid.UUID(value))
    return ids
