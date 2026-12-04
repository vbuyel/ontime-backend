# Telegram Bot API 10.3, https://core.telegram.org/bots/api. POST https://api.telegram.org/bot<token>/<method>
# with a JSON body, response {"ok": bool, "result": ...}; a wrong token gets 401 (404 when malformed). Used:
# sendMessage(chat_id, text, reply_markup={"inline_keyboard": [[{"text", "callback_data" (1-64 bytes)}]]}),
# setWebhook(url, secret_token, allowed_updates), getMe → User{id, username}, getWebhookInfo → WebhookInfo{url}.
# Telegram echoes secret_token in the X-Telegram-Bot-Api-Secret-Token header of every webhook request.
import secrets
from typing import Any

import httpx

from app.domain.errors import InvalidCredential
from app.domain.ports import CredentialConnector, Message, Notifier, Recipient, SenderCredential

UPDATES = ["message", "callback_query"]


def call(token: str, method: str, **params: Any) -> Any:
    response = httpx.post(f"https://api.telegram.org/bot{token}/{method}", json=params, timeout=5)
    return response.raise_for_status().json()["result"]


class TelegramBot(Notifier):
    """Sends from the business's own bot (`sender` = its credential secret) or from the shared OnTime bot."""

    def __init__(self, shared_token: str) -> None:
        self.shared_token = shared_token

    def send(self, sender: SenderCredential | None, recipient: Recipient, message: Message) -> None:
        if not recipient.telegram_chat_id:
            return
        params: dict[str, Any] = {"chat_id": recipient.telegram_chat_id, "text": message.text}
        if message.buttons:
            row = [{"text": label, "callback_data": data} for label, data in message.buttons]
            params["reply_markup"] = {"inline_keyboard": [row]}
        call(sender["token"] if sender else self.shared_token, "sendMessage", **params)

    def set_webhook(self, url: str, secret: str) -> None:
        call(self.shared_token, "setWebhook", url=url, secret_token=secret, allowed_updates=UPDATES)


class TelegramConnector(CredentialConnector):
    """A business's own bot from @BotFather. Form: `token`. Its webhook is `<webhook_base>/<bot id>`."""

    def __init__(self, webhook_base: str) -> None:
        self.webhook_base = webhook_base

    def connect(self, form: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        secret = {"token": form["token"], "webhook_secret": secrets.token_urlsafe(32)}
        me = self._call(secret, "getMe")
        bot_id = str(me["id"])
        if username := me.get("username"):
            secret["username"] = username
        self._call(
            secret, "setWebhook", url=self._url(bot_id), secret_token=secret["webhook_secret"], allowed_updates=UPDATES
        )
        return bot_id, secret

    def test(self, secret: dict[str, Any]) -> None:
        bot_id = self._call(secret, "getMe")["id"]
        if self._call(secret, "getWebhookInfo")["url"] != self._url(bot_id):
            raise InvalidCredential("Бот отправляет сообщения на другой адрес, подключите его заново")

    def _url(self, bot_id: int | str) -> str:
        return f"{self.webhook_base}/{bot_id}"

    def _call(self, secret: dict[str, Any], method: str, **params: Any) -> Any:
        try:
            return call(secret["token"], method, **params)
        except httpx.HTTPStatusError as error:
            raise InvalidCredential("Telegram не принял токен бота, скопируйте его из @BotFather заново") from error
