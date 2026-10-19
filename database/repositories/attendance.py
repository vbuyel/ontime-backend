"""Attendance confirmations of bookings."""
from __future__ import annotations

import uuid

from sqlalchemy.dialects.postgresql import insert as pg_insert

from database.models.booking import BookingAttendanceRow
from services.bookings.attendance import AbstractAttendanceRepository

from .base import BaseSqlRepository


class SqlAttendanceRepository(BaseSqlRepository, AbstractAttendanceRepository):
    def confirm(self, booking_id: uuid.UUID) -> bool:
        insert = pg_insert(BookingAttendanceRow).values(booking_id=booking_id)
        stmt = insert.on_conflict_do_nothing().returning(BookingAttendanceRow.booking_id)
        with self._transaction() as s:
            return s.execute(stmt).first() is not None

    def is_confirmed(self, booking_id: uuid.UUID) -> bool:
        with self._session() as s:
            return s.get(BookingAttendanceRow, booking_id) is not None
