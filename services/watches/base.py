"""Slot-watch contracts (abstract classes)."""
from __future__ import annotations

import uuid
from abc import abstractmethod
from datetime import datetime

from services.shared.base_event_handler import EventHandlingService
from services.shared.base_service import BaseService

from .models import SlotWatch, SlotWatchCreate


class AbstractWatchService(BaseService):
    """What a client does with their watches."""

    @abstractmethod
    def create(self, customer_id: str, data: SlotWatchCreate) -> SlotWatch:
        """Ask to be told when a busy time frees up. 409 if it is free right now."""

    @abstractmethod
    def list_for_customer(self, customer_id: str) -> list[SlotWatch]: ...

    @abstractmethod
    def cancel(self, customer_id: str, watch_id: str) -> None: ...


class AbstractWatchNotifier(EventHandlingService):
    """Tells clients their wanted time is free. Runs after booking events and as a sweep."""

    @abstractmethod
    def check(self, organization_id: uuid.UUID | None = None, now: datetime | None = None) -> int:
        """Notify every active watch whose time is free (of one organization, or all).
        Returns how many were notified."""
