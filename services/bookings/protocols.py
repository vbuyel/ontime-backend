"""Booking storage and validator protocols (ISP / DIP)."""
from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from services.availability.models import Slot
from services.pagination import DEFAULT_LIMIT


class SlotValidator(Protocol):
    def __call__(
        self,
        service_id: str,
        personnel_id: str,
        start: datetime,
        *,
        exclude_booking_id: str | None = None,
    ) -> Slot: ...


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
        held_until: datetime | None = None,
        payment: dict | None = None,
    ) -> dict: ...

    def get(self, booking_id: uuid.UUID) -> dict | None: ...

    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
        customer_id: uuid.UUID | None = None,
        personnel_id: uuid.UUID | None = None,
        statuses: Sequence[str] | None = None,
        starts_from: datetime | None = None,
        starts_to: datetime | None = None,
    ) -> tuple[list[dict], str | None]: ...

    def set_status(
        self,
        booking_id: uuid.UUID,
        new_status: str,
        allowed_from: set[str],
        *,
        require_started: bool = False,
        cancelled_by: str | None = None,
        cancellation_reason: str | None = None,
    ) -> dict: ...

    def reschedule(
        self,
        booking_id: uuid.UUID,
        new_starts_at: datetime,
        new_ends_at: datetime,
        held_until: datetime | None = None,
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
        exclude_booking_id: uuid.UUID | None = None,
    ) -> dict[uuid.UUID, list[tuple[datetime, datetime]]]: ...

    def expire_stale_holds(self, limit: int = 500) -> int: ...

    def list_confirmed_starting_between(
        self,
        after: datetime,
        until: datetime,
        *,
        cursor: tuple[datetime, uuid.UUID] | None = None,
        limit: int = 200,
    ) -> list[dict]: ...
