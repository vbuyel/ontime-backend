"""Telegram support chat service contract (abstract base class)."""
from __future__ import annotations

from abc import abstractmethod
from typing import Any

from services.shared.base_event_handler import EventHandlingService


class AbstractTelegramSupportService(EventHandlingService):
    """Telegram support chat. ``handle`` processes one stored update (idempotent: the
    relay redelivers on failure). Implemented by
    ``services.messaging.telegram.TelegramSupportService``."""

    @abstractmethod
    def receive(self, update: dict[str, Any]) -> bool:
        """Accept one update. ``False`` when it was ignored or already seen."""

    @abstractmethod
    def purge(self) -> int:
        """Retention: routing map, seen update ids, expired link tokens."""
