"""Notification preferences and Telegram account linking for any signed-in user."""
from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from core.config import settings
from services.exceptions import ConflictError
from services.messaging.base import AbstractMessagingService

from .telegram import hash_link_token

if TYPE_CHECKING:
    from services.messaging.repository import AbstractMessagingRepository

LINK_TTL = timedelta(minutes=15)


class MessagingService(AbstractMessagingService):
    def __init__(self, store: AbstractMessagingRepository) -> None:
        self._store = store

    def preferences(self, user_id: str) -> dict[str, Any]:
        uid = uuid.UUID(user_id)
        prefs = self._store.get_preferences(uid)
        return {**prefs.to_dict(), "telegram_linked": self._store.chat_for_user(uid) is not None}

    def set_preferences(self, user_id: str, email_enabled: bool, telegram_enabled: bool) -> None:
        self._store.set_preferences(uuid.UUID(user_id), email_enabled, telegram_enabled)

    def link_url(self, user_id: str) -> dict[str, str]:
        """A one-time deep link; opening it in Telegram sends ``/start <token>`` to the bot."""
        if not (settings.telegram_bot_token and settings.telegram_bot_username):
            raise ConflictError("Telegram is not configured")
        token = secrets.token_urlsafe(32)  # 43 chars, within Telegram's 64-char limit
        self._store.create_link_token(
            hash_link_token(token), uuid.UUID(user_id), datetime.now(UTC) + LINK_TTL
        )
        return {
            "deep_link": f"https://t.me/{settings.telegram_bot_username}?start={token}",
            "expires_in": str(int(LINK_TTL.total_seconds())),
        }

    def unlink(self, user_id: str) -> None:
        self._store.unlink_user(uuid.UUID(user_id))
