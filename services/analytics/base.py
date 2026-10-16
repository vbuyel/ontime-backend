"""Analytics service contract (abstract base class)."""
from __future__ import annotations

from abc import abstractmethod
from datetime import date

from services.analytics.models import BookingsReport, DashboardStats, RevenueReport
from services.shared.base_service import BaseService


class AbstractAnalyticsService(BaseService):
    """Analytics use cases. Implemented by ``services.analytics.service.AnalyticsService``."""

    @abstractmethod
    def dashboard(self, organization_id: str) -> DashboardStats:
        ...

    @abstractmethod
    def revenue(self, organization_id: str, month: str | None = None) -> RevenueReport:
        """Revenue of completed visits in *month* (``YYYY-MM``, default: the current one)."""

    @abstractmethod
    def bookings(
        self, organization_id: str, from_date: date | None = None, to_date: date | None = None
    ) -> BookingsReport:
        """Booking counts per status for visits starting between two local dates (inclusive)."""
