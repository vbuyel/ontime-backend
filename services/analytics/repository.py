"""Analytics storage contract (abstract repository)."""
from __future__ import annotations

import uuid
from abc import abstractmethod
from datetime import datetime

from services.analytics.records import DashboardRecord, DashboardWindow, RevenueRecord
from services.shared.base_repository import BaseRepository


class AbstractAnalyticsRepository(BaseRepository):
    """Analytics storage.

    Implemented by ``database.repositories.analytics.SqlAnalyticsRepository``.
    """

    @abstractmethod
    def dashboard(self, organization_id: uuid.UUID, window: DashboardWindow) -> DashboardRecord:
        ...

    @abstractmethod
    def revenue(
        self, organization_id: uuid.UUID, *, start: datetime, end: datetime, timezone: str
    ) -> RevenueRecord:
        ...

    @abstractmethod
    def booking_counts(
        self, organization_id: uuid.UUID, *, start: datetime, end: datetime
    ) -> dict[str, int]:
        """``{status: count}`` of the bookings starting in the window (all statuses)."""
