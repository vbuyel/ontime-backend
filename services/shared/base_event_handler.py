"""Base class of the services that react to domain events delivered by the outbox relay."""
from __future__ import annotations

from abc import abstractmethod

from services.shared.base_service import BaseService
from services.shared.events import DomainEvent


class EventHandlingService(BaseService):
    """A domain service subscribed to the ``EventBus``.

    ``handle`` runs only in the relay (worker process) and MUST be idempotent:
    ``event.id`` is the dedupe key, an event is redelivered when any handler fails.
    """

    #: The domain events this handler subscribes to (see ``EventBus.register``).
    events: tuple[str, ...] = ()

    @abstractmethod
    def handle(self, event: DomainEvent) -> None:
        """React to one domain event."""
