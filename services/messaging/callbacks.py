"""Pressed inline buttons: ``callback_query`` updates routed to handlers by prefix."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from services.exceptions import DomainError
from services.logging import get_logger
from services.shared.events import DomainEvent

from .callbacks_base import (
    AbstractCallbackDispatcher,
    CallbackAction,
    CallbackHandler,
    CallbackReply,
)
from .ports import TelegramApi
from .repository import AbstractMessagingRepository
from .telegram import EVENT_CALLBACK, TelegramSendError

log = get_logger(__name__)

TEXT_NOT_LINKED = "Telegram не подключён к аккаунту OnTime."
TEXT_STALE = "Эта кнопка больше не работает."
TEXT_FAILED = "Не получилось выполнить действие. Откройте OnTime."


class CallbackDispatcher(AbstractCallbackDispatcher):
    events = (EVENT_CALLBACK,)

    def __init__(
        self,
        store: AbstractMessagingRepository,
        api: TelegramApi,
        handlers: Sequence[CallbackHandler],
    ) -> None:
        self._store = store
        self._api = api
        self._handlers = {handler.prefix: handler for handler in handlers}
        if len(self._handlers) != len(handlers):
            raise ValueError("Two callback handlers share a prefix")

    def handle(self, event: DomainEvent) -> None:
        task = event.data
        chat_id, message_id = int(task["chat_id"]), int(task["message_id"])
        reply = self._respond(chat_id, message_id, str(task["data"]))
        self._quietly(self._api.answer_callback, str(task["callback_id"]), reply.toast)
        if reply.text:
            self._quietly(self._api.edit_message, chat_id, message_id, reply.text, reply.buttons)

    def _respond(self, chat_id: int, message_id: int, data: str) -> CallbackReply:
        user_id = self._store.user_for_chat(chat_id)
        if user_id is None:
            return CallbackReply(toast=TEXT_NOT_LINKED)
        prefix, _, payload = data.partition(":")
        handler = self._handlers.get(prefix)
        if handler is None:
            return CallbackReply(toast=TEXT_STALE)
        try:
            return handler.handle(CallbackAction(user_id, chat_id, message_id, payload))
        except DomainError as exc:
            log.info("telegram.callback_refused", prefix=prefix, reason=str(exc))
            return CallbackReply(toast=TEXT_FAILED)

    @staticmethod
    def _quietly(call: Callable[..., None], *args: Any) -> None:
        """Answering / editing is cosmetic: a stale query must not make the relay retry."""
        try:
            call(*args)
        except TelegramSendError as exc:
            log.info("telegram.callback_reply_failed", error=str(exc))
