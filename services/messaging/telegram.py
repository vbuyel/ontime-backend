"""Telegram support bot: users write to the bot, admins answer by replying in the admin chat."""
from __future__ import annotations

import hmac
from typing import TYPE_CHECKING, Any, Protocol

import httpx

from core.config import settings
from services.logging import get_logger

if TYPE_CHECKING:
    from database.repositories.messaging import SqlMessagingRepository

log = get_logger(__name__)


class TelegramApi(Protocol):
    def forward_message(self, to_chat: str, from_chat: int, message_id: int) -> int:
        """Returns the id of the message created in *to_chat*."""
        ...

    def send_message(self, chat_id: int | str, text: str) -> None: ...


class HttpTelegramApi:
    """Plain ``httpx`` against the Bot API (aiogram is async; this app is synchronous)."""

    def __init__(self, token: str, timeout: float = 10.0) -> None:
        self._base = f"https://api.telegram.org/bot{token}"
        self._http = httpx.Client(timeout=timeout)

    def _call(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        resp = self._http.post(f"{self._base}/{method}", json=payload)
        resp.raise_for_status()
        return resp.json().get("result", {})

    def forward_message(self, to_chat: str, from_chat: int, message_id: int) -> int:
        return int(
            self._call(
                "forwardMessage",
                {"chat_id": to_chat, "from_chat_id": from_chat, "message_id": message_id},
            )["message_id"]
        )

    def send_message(self, chat_id: int | str, text: str) -> None:
        self._call("sendMessage", {"chat_id": chat_id, "text": text})


def valid_secret(header: str | None) -> bool:
    expected = settings.telegram_webhook_secret
    return header is not None and bool(expected) and hmac.compare_digest(header, expected)


class TelegramSupportService:
    def __init__(self, store: SqlMessagingRepository, api: TelegramApi) -> None:
        self._store = store
        self._api = api

    def handle_update(self, update: dict[str, Any]) -> None:
        message = update.get("message")
        if not message:
            return
        chat_id = message["chat"]["id"]
        if str(chat_id) == settings.telegram_admin_chat_id:
            self._admin_reply(message)
        else:
            self._user_message(chat_id, message)

    def _user_message(self, chat_id: int, message: dict[str, Any]) -> None:
        copy_id = self._api.forward_message(
            settings.telegram_admin_chat_id, chat_id, message["message_id"]
        )
        self._store.remember_message(copy_id, chat_id)

    def _admin_reply(self, message: dict[str, Any]) -> None:
        replied = (message.get("reply_to_message") or {}).get("message_id")
        text = message.get("text")
        if replied is None or not text:
            return
        user_chat = self._store.user_chat_for(int(replied))
        if user_chat is None:
            log.info("telegram.reply_without_thread")
            return
        self._api.send_message(user_chat, text)
