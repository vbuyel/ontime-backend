"""Contracts of the inline-button pipeline: who handles a pressed button, and how."""
from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass

from services.messaging.ports import Keyboard
from services.shared.base_event_handler import EventHandlingService


@dataclass(frozen=True)
class CallbackAction:
    """One pressed button. ``user_id`` is the account bound to the chat that pressed it."""

    user_id: uuid.UUID
    chat_id: int
    message_id: int
    payload: str  # the ``callback_data`` after ``<prefix>:``


@dataclass(frozen=True)
class CallbackReply:
    """What the bot answers: a toast, and optionally a replacement for the pressed message."""

    toast: str | None = None
    text: str | None = None
    buttons: Keyboard = ()


class CallbackHandler(ABC):
    """Serves every button whose ``callback_data`` starts with ``<prefix>:``.

    ``handle`` must be idempotent: Telegram and the outbox both redeliver. It must check
    that ``action.user_id`` owns whatever the button refers to.
    """

    prefix: str

    @abstractmethod
    def handle(self, action: CallbackAction) -> CallbackReply: ...


class AbstractCallbackDispatcher(EventHandlingService):
    """Routes ``telegram.callback`` events to the registered ``CallbackHandler``."""
