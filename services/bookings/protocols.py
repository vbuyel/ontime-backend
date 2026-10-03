"""Booking storage and validator protocols (ISP / DIP)."""
from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from services.availability.models import Slot
from services.pagination import DEFAULT_LIMIT

SlotValidator = Callable[[str, str, datetime], Slot]


class BookingStore(Protocol):
    def add(
        self,
        booking_id: uuid.UUID,
        organization_id: uuid.UUID,
        customer_id: uuid.UUID,
        service_id: uuid.UUID,
        personnel_id: uuid.UUID,
        starts_at: datetime,
        ends_at: datetime,
        price_amount: Decimal,
        price_currency: str,
        service_version: int,
        initial_status: str,
    ) -> dict: ...

    def get(self, booking_id: uuid.UUID) -> dict | None: ...

    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
        customer_id: uuid.UUID | None = None,
        personnel_id: uuid.UUID | None = None,
    ) -> tuple[list[dict], str | None]: ...

    def set_status(
        self,
        booking_id: uuid.UUID,
        new_status: str,
        allowed_from: set[str],
    ) -> dict: ...

    def reschedule(
        self,
        booking_id: uuid.UUID,
        new_starts_at: datetime,
        new_ends_at: datetime,
    ) -> dict: ...

    def is_occupied(
        self,
        personnel_id: uuid.UUID,
        starts_at: datetime,
        ends_at: datetime,
        exclude_booking_id: uuid.UUID | None,
    ) -> bool: ...

    def get_occupied_intervals(
        self,
        personnel_ids: list[uuid.UUID],
        starts_at: datetime,
        ends_at: datetime,
    ) -> dict[uuid.UUID, list[tuple[datetime, datetime]]]: ...
