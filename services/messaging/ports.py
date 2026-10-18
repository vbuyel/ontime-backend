"""Telegram Bot API port."""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

# Telegram rejects ``callback_data`` longer than this many bytes.
MAX_CALLBACK_BYTES = 64


@dataclass(frozen=True)
class Button:
    """An inline button: either a callback (``data``) or a link (``url``)."""

    text: str
    data: str | None = None
    url: str | None = None

    def __post_init__(self) -> None:
        if (self.data is None) == (self.url is None):
            raise ValueError("A button carries either callback data or a url")
        if self.data is not None and len(self.data.encode()) > MAX_CALLBACK_BYTES:
            raise ValueError("Callback data is longer than 64 bytes")

    def to_dict(self) -> dict[str, str]:
        value = self.data if self.data is not None else self.url
        return {"text": self.text, "data" if self.data is not None else "url": str(value)}


Keyboard = Sequence[Sequence[Button]]


def keyboard_to_json(rows: Keyboard) -> list[list[dict[str, str]]]:
    """A keyboard as plain JSON (it is stored in the message queue)."""
    return [[button.to_dict() for button in row] for row in rows]


def keyboard_from_json(raw: Any) -> tuple[tuple[Button, ...], ...]:
    """Inverse of ``keyboard_to_json``; ``None`` or malformed input is an empty keyboard."""
    if not isinstance(raw, list):
        return ()
    return tuple(
        tuple(Button(text=b["text"], data=b.get("data"), url=b.get("url")) for b in row)
        for row in raw
    )


class TelegramApi(ABC):
    @abstractmethod
    def forward_message(self, to_chat: str, from_chat: int, message_id: int) -> int:
        """Returns the id of the message created in *to_chat*."""

    @abstractmethod
    def send_message(
        self, chat_id: int | str, text: str, buttons: Keyboard | None = None
    ) -> None: ...

    @abstractmethod
    def answer_callback(self, callback_id: str, text: str | None = None) -> None:
        """Stop the spinner on a pressed button, optionally with a short toast."""

    @abstractmethod
    def edit_message(
        self, chat_id: int, message_id: int, text: str, buttons: Keyboard | None = None
    ) -> None:
        """Replace a message's text; without *buttons* its keyboard is removed."""
