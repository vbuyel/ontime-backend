"""Telegram Bot API port."""
from __future__ import annotations

from abc import ABC, abstractmethod


class TelegramApi(ABC):
    @abstractmethod
    def forward_message(self, to_chat: str, from_chat: int, message_id: int) -> int:
        """Returns the id of the message created in *to_chat*."""

    @abstractmethod
    def send_message(self, chat_id: int | str, text: str) -> None: ...
