"""Attendance: a client's "I will come" answer to a reminder (storage contract)."""
from __future__ import annotations

import uuid
from abc import abstractmethod

from services.shared.base_repository import BaseRepository


class AbstractAttendanceRepository(BaseRepository):
    """Implemented by ``database.repositories.attendance.SqlAttendanceRepository``."""

    @abstractmethod
    def confirm(self, booking_id: uuid.UUID) -> bool:
        """Record the answer; ``False`` when it was already recorded (idempotent)."""

    @abstractmethod
    def is_confirmed(self, booking_id: uuid.UUID) -> bool: ...
