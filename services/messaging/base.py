"""Messaging preferences service contract (abstract base class)."""
from __future__ import annotations

from abc import abstractmethod
from typing import Any

from services.shared.base_service import BaseService


class AbstractMessagingService(BaseService):
    """Messaging preferences use cases.

    Implemented by ``services.messaging.service.MessagingService``.
    """

    @abstractmethod
    def preferences(self, user_id: str) -> dict[str, Any]: ...

    @abstractmethod
    def set_preferences(
        self,
        user_id: str,
        email_enabled: bool,
        telegram_enabled: bool,
        reminder_leads: list[int] | None = None,
    ) -> None:
        """Save channel consent; ``reminder_leads`` (minutes before a visit) is optional."""

    @abstractmethod
    def link_url(self, user_id: str) -> dict[str, str]:
        """A one-time deep link; opening it in Telegram sends ``/start <token>`` to the bot."""

    @abstractmethod
    def unlink(self, user_id: str) -> None: ...
