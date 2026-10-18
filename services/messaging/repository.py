"""Messaging (Telegram) storage contract (abstract repository)."""
from __future__ import annotations

import uuid
from abc import abstractmethod
from datetime import datetime, timedelta
from typing import Any

from services.messaging.records import ContactRecord, PreferencesRecord
from services.messaging.telegram import LinkResult
from services.shared.base_repository import BaseRepository


class AbstractMessagingRepository(BaseRepository):
    """Messaging (Telegram) storage.

    Implemented by ``database.repositories.messaging.SqlMessagingRepository``.
    """

    @abstractmethod
    def get_preferences(self, user_id: uuid.UUID) -> PreferencesRecord:
        ...

    @abstractmethod
    def set_preferences(
        self,
        user_id: uuid.UUID,
        email_enabled: bool,
        telegram_enabled: bool,
        reminder_leads: tuple[int, ...] | None = None,
    ) -> None:
        """Upsert the consent flags; ``reminder_leads=None`` keeps the stored choice."""

    @abstractmethod
    def chat_for_user(self, user_id: uuid.UUID) -> int | None:
        ...

    @abstractmethod
    def customer_for_user(self, user_id: uuid.UUID) -> uuid.UUID | None:
        """The client profile behind a customer account (``None`` for staff)."""

    @abstractmethod
    def user_for_chat(self, chat_id: int) -> uuid.UUID | None:
        ...

    @abstractmethod
    def unlink_user(self, user_id: uuid.UUID) -> bool:
        ...

    @abstractmethod
    def unlink_chat(self, chat_id: int) -> bool:
        ...

    @abstractmethod
    def create_link_token(
        self, token_hash: str, user_id: uuid.UUID, expires_at: datetime
    ) -> None:
        """Mint a token. A user has one pending link at a time: older ones are dropped."""

    @abstractmethod
    def consume_link_token(self, token_hash: str, chat_id: int) -> LinkResult:
        """Single use: consume the token and bind *chat_id* to the user who minted it."""

    @abstractmethod
    def accept_update(self, update_id: int, event_type: str, payload: dict[str, Any]) -> bool:
        """Remember *update_id* and queue its processing, atomically."""

    @abstractmethod
    def remember_message(
        self, admin_chat_id: int, admin_message_id: int, user_chat_id: int
    ) -> None:
        ...

    @abstractmethod
    def user_chat_for(self, admin_chat_id: int, admin_message_id: int) -> int | None:
        ...

    @abstractmethod
    def purge(self, older_than: timedelta) -> int:
        ...

    @abstractmethod
    def customer_contact(self, customer_id: uuid.UUID) -> ContactRecord:
        """Channels of the account behind a customer profile (none for a walk-in client)."""

    @abstractmethod
    def staff_contacts(
        self, organization_id: uuid.UUID, personnel_id: uuid.UUID | None
    ) -> list[ContactRecord]:
        """The booking's master and every admin of the organization — one entry per user."""
