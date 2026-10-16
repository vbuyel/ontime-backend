"""Audit service contract (abstract base class)."""
from __future__ import annotations

from abc import abstractmethod

from services.audit.models import AuditEntry
from services.pagination import DEFAULT_LIMIT, Page
from services.shared.base_event_handler import EventHandlingService


class AbstractAuditService(EventHandlingService):
    """Audit use cases. Implemented by ``services.audit.service.AuditService``."""

    @abstractmethod
    def list_all(
        self,
        organization_id: str | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> Page[AuditEntry]:
        ...
