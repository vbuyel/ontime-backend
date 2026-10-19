"""Telegram bot: account linking and tech support (notifications are sent by the
notification queue through the same ``TelegramApi``).

Inbound updates are *stored, then processed*, like the Stripe webhook: the request only
verifies the secret, classifies the update and writes it to the transactional outbox
(``telegram_updates`` makes that idempotent, because Telegram redelivers until it gets a
2xx). The worker performs the Bot API calls with the usual retry / dead-letter rules.

Security rules enforced here:

* ``/start <token>`` is consumed by the linking path and is **never** forwarded to the
  support chat; the raw token is not persisted either (only its hash reaches the outbox).
* Only private chats are served; the admin chat is the single exception.
* The bot token never appears in an error: adapter errors are rebuilt without the URL.
* No ``parse_mode`` is ever sent, so names interpolated into a message cannot inject
  markup or links.
"""
from __future__ import annotations

import hashlib
import hmac
from datetime import timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, Any

import httpx

from core.config import settings
from services.logging import get_logger
from services.messaging.telegram_base import AbstractTelegramSupportService
from services.shared.events import DomainEvent

from .ports import Keyboard, TelegramApi

if TYPE_CHECKING:
    from services.messaging.repository import AbstractMessagingRepository

log = get_logger(__name__)

EVENT_UPDATE = "telegram.update"
EVENT_CALLBACK = "telegram.callback"

# Retention of the support routing map, seen update ids and expired link tokens.
RETENTION = timedelta(days=30)

TEXT_LINKED = (
    "Готово! Telegram подключён к OnTime. Уведомления о записях будут приходить сюда. "
    "Чтобы отключить, отправьте /stop."
)
TEXT_ALREADY_LINKED = "Этот Telegram уже подключён к OnTime. Отключить: /stop."
TEXT_LINK_INVALID = (
    "Ссылка недействительна или устарела. Создайте новую в настройках уведомлений OnTime."
)
TEXT_LINK_CONFLICT = (
    "Этот Telegram уже подключён к другому аккаунту OnTime. "
    "Отправьте /stop, затем создайте новую ссылку."
)
TEXT_STOPPED = "Telegram отключён. Уведомления здесь больше приходить не будут."
TEXT_HELP = (
    "Это бот OnTime. Чтобы получать уведомления, откройте настройки уведомлений в OnTime и "
    "нажмите «Подключить Telegram». Любое другое сообщение уйдёт в поддержку. "
    "/stop — отключить уведомления."
)


class TelegramSendError(Exception):
    """A Bot API call failed. The message never contains the request URL (the token)."""

    def __init__(self, message: str, *, permanent: bool = False) -> None:
        super().__init__(message)
        self.permanent = permanent  # retrying cannot help: the recipient blocked the bot, ...


class HttpTelegramApi(TelegramApi):
    """Plain ``httpx`` against the Bot API (aiogram is async; this app is synchronous)."""

    def __init__(self, token: str, timeout: float = 10.0) -> None:
        self._base = f"https://api.telegram.org/bot{token}"
        self._http = httpx.Client(timeout=timeout)

    def _call(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        # The token is part of the URL, and httpx puts the URL into its exception text,
        # so errors are rebuilt here from non-sensitive parts only (and with
        # ``from None``: no chained traceback that would print the original again).
        try:
            resp = self._http.post(f"{self._base}/{method}", json=payload)
        except httpx.HTTPError as exc:
            raise TelegramSendError(f"{method}: {type(exc).__name__}") from None
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if resp.status_code != 200 or not body.get("ok", False):
            description = str(body.get("description", ""))[:200]
            # 403: blocked / deactivated / removed. 400 "chat not found": never started.
            permanent = resp.status_code == 403 or (
                resp.status_code == 400 and "chat not found" in description.lower()
            )
            raise TelegramSendError(
                f"{method}: {resp.status_code} {description}".strip(), permanent=permanent
            )
        result = body.get("result")
        return result if isinstance(result, dict) else {}

    def forward_message(self, to_chat: str, from_chat: int, message_id: int) -> int:
        return int(
            self._call(
                "forwardMessage",
                {"chat_id": to_chat, "from_chat_id": from_chat, "message_id": message_id},
            )["message_id"]
        )

    def send_message(
        self, chat_id: int | str, text: str, buttons: Keyboard | None = None
    ) -> None:
        # No parse_mode: the text is delivered as plain text.
        self._call("sendMessage", {"chat_id": chat_id, "text": text, **_markup(buttons)})

    def answer_callback(self, callback_id: str, text: str | None = None) -> None:
        payload: dict[str, Any] = {"callback_query_id": callback_id}
        if text:
            payload["text"] = text[:200]
        self._call("answerCallbackQuery", payload)

    def edit_message(
        self, chat_id: int, message_id: int, text: str, buttons: Keyboard | None = None
    ) -> None:
        payload = {"chat_id": chat_id, "message_id": message_id, "text": text}
        # An explicit empty keyboard is what removes the old one.
        markup = _markup(buttons) or {"reply_markup": {"inline_keyboard": []}}
        self._call("editMessageText", payload | markup)


def valid_secret(header: str | None) -> bool:
    expected = settings.telegram_webhook_secret
    if header is None or not expected:
        return False
    # compare_digest raises on non-ASCII str; compare bytes.
    return hmac.compare_digest(header.encode(), expected.encode())


def hash_link_token(token: str) -> str:
    """Link tokens are stored (and queued) as a hash: a database read cannot link."""
    return hashlib.sha256(token.encode()).hexdigest()


class LinkResult(StrEnum):
    LINKED = "linked"
    INVALID = "invalid"  # unknown, expired, already used, or the user is gone
    CONFLICT = "conflict"  # this chat is bound to a different user


class TelegramSupportService(AbstractTelegramSupportService):
    events = (EVENT_UPDATE,)

    def __init__(self, store: AbstractMessagingRepository, api: TelegramApi) -> None:
        self._store = store
        self._api = api

    # ------------------------------------------------------------------
    # Request side: classify, strip secrets, persist. No network calls.
    # ------------------------------------------------------------------
    def receive(self, update: dict[str, Any]) -> bool:
        """Accept one update. ``False`` when it was ignored or already seen."""
        update_id = update.get("update_id")
        if not isinstance(update_id, int) or isinstance(update_id, bool):
            return False
        task = self._classify(update)
        if task is None:
            return False
        event = EVENT_CALLBACK if task["kind"] == "callback" else EVENT_UPDATE
        return self._store.accept_update(update_id, event, task)

    def _classify(self, update: dict[str, Any]) -> dict[str, Any] | None:
        member = update.get("my_chat_member")
        if isinstance(member, dict):
            return _classify_membership(member)
        callback = update.get("callback_query")
        if isinstance(callback, dict):
            return _classify_callback(callback)
        message = update.get("message")
        if not isinstance(message, dict):
            return None
        chat = message.get("chat") or {}
        chat_id, message_id = chat.get("id"), message.get("message_id")
        if not isinstance(chat_id, int) or not isinstance(message_id, int):
            return None
        text = message.get("text")
        text = text if isinstance(text, str) else None
        admin_chat = settings.telegram_admin_chat_id
        if admin_chat and str(chat_id) == admin_chat:
            return self._classify_admin(message, chat_id, text)
        if chat.get("type") != "private":
            return None  # the bot only talks to people one-to-one
        return self._classify_private(chat_id, message_id, text)

    def _classify_private(
        self, chat_id: int, message_id: int, text: str | None
    ) -> dict[str, Any]:
        command, argument = self._command(text)
        if command == "start" and argument:
            return {"kind": "link", "chat_id": chat_id, "token_hash": hash_link_token(argument)}
        if command in ("start", "help"):
            return {"kind": "help", "chat_id": chat_id}
        if command == "stop":
            return {"kind": "unlink", "chat_id": chat_id, "notify": True}
        return {"kind": "support", "chat_id": chat_id, "message_id": message_id}

    @staticmethod
    def _classify_admin(
        message: dict[str, Any], chat_id: int, text: str | None
    ) -> dict[str, Any] | None:
        replied = (message.get("reply_to_message") or {}).get("message_id")
        if not isinstance(replied, int) or not text:
            return None
        return {"kind": "answer", "chat_id": chat_id, "reply_to": replied, "text": text}

    @staticmethod
    def _command(text: str | None) -> tuple[str | None, str]:
        if not text or not text.startswith("/"):
            return None, ""
        head, _, rest = text.partition(" ")
        name = head[1:].split("@", 1)[0].lower()
        return name, rest.strip()

    # ------------------------------------------------------------------
    # Worker side
    # ------------------------------------------------------------------
    def handle(self, event: DomainEvent) -> None:
        """Process one stored update. Idempotent: the relay redelivers on failure."""
        task = event.data
        kind = task.get("kind")
        chat_id = int(task["chat_id"])  # always set by ``_classify``
        if kind == "link":
            self._link(chat_id, str(task["token_hash"]))
        elif kind == "unlink":
            self._store.unlink_chat(chat_id)
            if task.get("notify"):
                self._api.send_message(chat_id, TEXT_STOPPED)
        elif kind == "help":
            self._api.send_message(chat_id, TEXT_HELP)
        elif kind == "support":
            self._forward_to_support(chat_id, int(task["message_id"]))
        elif kind == "answer":
            self._answer(chat_id, int(task["reply_to"]), str(task["text"]))
        else:
            log.warning("telegram.unknown_task", kind=str(kind))

    def _link(self, chat_id: int, token_hash: str) -> None:
        result = self._store.consume_link_token(token_hash, chat_id)
        if result is LinkResult.LINKED:
            self._api.send_message(chat_id, TEXT_LINKED)
        elif result is LinkResult.CONFLICT:
            self._api.send_message(chat_id, TEXT_LINK_CONFLICT)
        elif self._store.user_for_chat(chat_id) is not None:
            # Redelivery of an update that already linked this chat (the reply failed),
            # or a stale link opened from an already linked chat.
            self._api.send_message(chat_id, TEXT_ALREADY_LINKED)
        else:
            self._api.send_message(chat_id, TEXT_LINK_INVALID)

    def _forward_to_support(self, chat_id: int, message_id: int) -> None:
        admin_chat = settings.telegram_admin_chat_id
        if not admin_chat:
            log.info("telegram.support_not_configured")
            return
        copy_id = self._api.forward_message(admin_chat, chat_id, message_id)
        self._store.remember_message(int(admin_chat), copy_id, chat_id)

    def _answer(self, admin_chat_id: int, replied: int, text: str) -> None:
        user_chat = self._store.user_chat_for(admin_chat_id, replied)
        if user_chat is None:
            log.info("telegram.reply_without_thread")
            return
        self._api.send_message(user_chat, text)

    def purge(self) -> int:
        """Retention: routing map, seen update ids, expired link tokens."""
        removed = self._store.purge(RETENTION)
        if removed:
            log.info("telegram.purged", count=removed)
        return removed


def _classify_membership(member: dict[str, Any]) -> dict[str, Any] | None:
    """The user blocked the bot: nothing can be sent to them any more."""
    chat = member.get("chat") or {}
    status = (member.get("new_chat_member") or {}).get("status")
    if chat.get("type") == "private" and status in ("kicked", "left"):
        return {"kind": "unlink", "chat_id": chat["id"], "notify": False}
    return None


def _classify_callback(callback: dict[str, Any]) -> dict[str, Any] | None:
    """A pressed inline button. Only buttons in a private chat are served."""
    message = callback.get("message") or {}
    chat = message.get("chat") or {}
    callback_id, data = callback.get("id"), callback.get("data")
    chat_id, message_id = chat.get("id"), message.get("message_id")
    if chat.get("type") != "private":
        return None
    if not (isinstance(callback_id, str) and isinstance(data, str)):
        return None
    if not (isinstance(chat_id, int) and isinstance(message_id, int)):
        return None
    return {
        "kind": "callback",
        "chat_id": chat_id,
        "message_id": message_id,
        "callback_id": callback_id,
        "data": data,
    }


def _markup(buttons: Keyboard | None) -> dict[str, Any]:
    """The ``reply_markup`` field of a Bot API call (empty when there is no keyboard)."""
    if not buttons:
        return {}
    rows = [[_inline(b) for b in row] for row in buttons]
    return {"reply_markup": {"inline_keyboard": rows}}


def _inline(button: Any) -> dict[str, str]:
    if button.data is not None:
        return {"text": button.text, "callback_data": button.data}
    return {"text": button.text, "url": button.url}
