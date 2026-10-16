"""Calendar-sync integration service contract (abstract base class)."""
from __future__ import annotations

from abc import abstractmethod

from services.integrations.models import CalendarEvent
from services.pagination import DEFAULT_LIMIT, Page
from services.shared.base_event_handler import EventHandlingService


class AbstractIntegrationService(EventHandlingService):
    """Calendar-sync integration use cases.

    Implemented by ``services.integrations.service.IntegrationService``.
    """

    @abstractmethod
    def list_calendar_events(
        self,
        organization_id: str | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> Page[CalendarEvent]: ...
