"""A client's slot watches."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from services.catalog.base import AbstractCatalogService
from services.customers.base import AbstractCustomerService
from services.exceptions import ConflictError, NotFoundError, QuotaExceededError, ValidationError
from services.personnel.base import AbstractPersonnelService

from .base import AbstractWatchService
from .finder import WindowFinder
from .models import SlotWatch, SlotWatchCreate
from .records import NewSlotWatch, SlotWatchRecord
from .repository import AbstractWatchRepository

MAX_ACTIVE = 10
MAX_WINDOW = timedelta(hours=24)
MAX_AHEAD = timedelta(days=60)
LIST_LIMIT = 50


class WatchService(AbstractWatchService):
    def __init__(
        self,
        store: AbstractWatchRepository,
        catalog: AbstractCatalogService,
        personnel: AbstractPersonnelService,
        customers: AbstractCustomerService,
        finder: WindowFinder,
    ) -> None:
        self._store = store
        self._catalog = catalog
        self._personnel = personnel
        self._customers = customers
        self._finder = finder

    def create(self, customer_id: str, data: SlotWatchCreate) -> SlotWatch:
        _check_window(data, datetime.now(UTC))
        self._customers.get(customer_id)
        organization_id = self._organization_of(data)
        customer = uuid.UUID(customer_id)
        if self._store.count_active(customer) >= MAX_ACTIVE:
            raise QuotaExceededError(f"At most {MAX_ACTIVE} active watches")
        if self._finder.free(data.service_id, data.personnel_id, data.window_start, data.window_end):
            raise ConflictError("This time is free right now: book it")
        return _to_domain(self._store.add(_new(data, organization_id, customer)))

    def list_for_customer(self, customer_id: str) -> list[SlotWatch]:
        rows = self._store.list_for_customer(uuid.UUID(customer_id), LIST_LIMIT)
        return [_to_domain(row) for row in rows]

    def cancel(self, customer_id: str, watch_id: str) -> None:
        try:
            watch = uuid.UUID(watch_id)
        except ValueError:
            raise NotFoundError("Watch not found") from None
        if not self._store.cancel(watch, uuid.UUID(customer_id)):
            raise NotFoundError("Watch not found")

    def _organization_of(self, data: SlotWatchCreate) -> uuid.UUID:
        offered = self._catalog.get(data.service_id)
        if not offered.active:
            raise ValidationError("Service is not active")
        if data.personnel_id is not None:
            master = self._personnel.get(data.personnel_id)
            if master.organization_id != offered.organization_id:
                raise ValidationError("Service and personnel belong to different organizations")
        return uuid.UUID(offered.organization_id)


def _check_window(data: SlotWatchCreate, now: datetime) -> None:
    if data.window_start.tzinfo is None or data.window_end.tzinfo is None:
        raise ValidationError("The time must include a timezone")
    if data.window_end < data.window_start:
        raise ValidationError("The window ends before it starts")
    if data.window_end - data.window_start > MAX_WINDOW:
        raise ValidationError("The window is longer than one day")
    if data.window_end <= now:
        raise ValidationError("That time has already passed")
    if data.window_start > now + MAX_AHEAD:
        raise ValidationError("Too far ahead")


def _new(data: SlotWatchCreate, organization_id: uuid.UUID, customer_id: uuid.UUID) -> NewSlotWatch:
    return NewSlotWatch(
        id=uuid.uuid4(),
        organization_id=organization_id,
        customer_id=customer_id,
        service_id=uuid.UUID(data.service_id),
        personnel_id=uuid.UUID(data.personnel_id) if data.personnel_id else None,
        window_start=data.window_start.astimezone(UTC),
        window_end=data.window_end.astimezone(UTC),
    )


def _to_domain(row: SlotWatchRecord) -> SlotWatch:
    return SlotWatch(**row.to_api_dict())
