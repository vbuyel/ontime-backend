"""Values returned by the messaging repository."""
from __future__ import annotations

from dataclasses import dataclass

from services.shared.base_record import BaseRecord


@dataclass(frozen=True, kw_only=True)
class PreferencesRecord(BaseRecord):
    email_enabled: bool
    telegram_enabled: bool


@dataclass(frozen=True, kw_only=True)
class ContactRecord(BaseRecord):
    """Where and how one person is notified. ``user_id`` is ``None`` without an account."""

    user_id: str | None
    email: str | None
    role: str | None
    chat_id: int | None
    email_enabled: bool
    telegram_enabled: bool


NO_CONTACT = ContactRecord(
    user_id=None,
    email=None,
    role=None,
    chat_id=None,
    email_enabled=True,
    telegram_enabled=False,
)
