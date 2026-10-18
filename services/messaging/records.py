"""Values returned by the messaging repository."""
from __future__ import annotations

from dataclasses import dataclass

from services.shared.base_record import BaseRecord

# How long before a visit a client may ask to be reminded, in minutes (3 d, 24 h, 12 h, 3 h, 1 h).
REMINDER_LEAD_CHOICES: tuple[int, ...] = (4320, 1440, 720, 180, 60)
MAX_REMINDER_LEADS = 3
DEFAULT_REMINDER_LEADS: tuple[int, ...] = (1440,)


@dataclass(frozen=True, kw_only=True)
class PreferencesRecord(BaseRecord):
    email_enabled: bool
    telegram_enabled: bool
    reminder_leads: tuple[int, ...] = DEFAULT_REMINDER_LEADS


@dataclass(frozen=True, kw_only=True)
class ContactRecord(BaseRecord):
    """Where and how one person is notified. ``user_id`` is ``None`` without an account."""

    user_id: str | None
    email: str | None
    role: str | None
    chat_id: int | None
    email_enabled: bool
    telegram_enabled: bool
    reminder_leads: tuple[int, ...] = DEFAULT_REMINDER_LEADS


NO_CONTACT = ContactRecord(
    user_id=None,
    email=None,
    role=None,
    chat_id=None,
    email_enabled=True,
    telegram_enabled=False,
)
