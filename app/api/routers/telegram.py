import re
import threading
from hmac import compare_digest
from typing import Annotated, Any

from cachetools import TTLCache
from fastapi import APIRouter, Cookie, Header
from sqlalchemy.orm import Session

from app.api.deps import (
    AuthDep,
    BookingDep,
    ClientsDep,
    CredentialsDep,
    EngineDep,
    SessionDep,
    client_telegram_link,
    shared_bot_id,
    telegram_signers,
)
from app.api.schemas import ClientTelegramLinkOut
from app.config import settings
from app.domain.booking import ClientData
from app.domain.entities import Client, Organization, Record
from app.domain.errors import DomainError, NotFound, Unauthorized
from app.domain.events import TelegramMessage
from app.domain.services.booking import BookingService
from app.domain.services.clients import ClientService
from app.domain.workflows.engine import WorkflowEngine

router = APIRouter(prefix="/telegram")

LINKS: dict[str, tuple[type[Organization | Client], str, str]] = {
    "o": (Organization, "owner_telegram_chat_id", "Готово! Сюда будут приходить уведомления для владельца."),
    "c": (Client, "telegram_chat_id", "Готово! Сюда будут приходить уведомления о ваших записях."),
}
ASK_PHONE = {
    "keyboard": [[{"text": "Поделиться номером", "request_contact": True}]],
    "resize_keyboard": True,
    "one_time_keyboard": True,
}
OFFER_MARKETING = "Хотите получать акции и новости? Отписаться можно в любой момент."


def offer_marketing(org_id: int) -> dict[str, Any]:
    return {"inline_keyboard": [[{"text": "Получать акции и новости", "callback_data": f"subscribe:{org_id}"}]]}


# Telegram sends one message at a time, so the AI's chat history is kept here: in memory, for an hour of silence
HISTORY_TURNS = 20
chats: TTLCache[tuple[str, int], list[dict[str, str]]] = TTLCache(maxsize=10_000, ttl=60 * 60)
chats_lock = threading.Lock()


def reply(chat_id: int, text: str, markup: dict[str, Any] | None = None) -> dict[str, Any]:
    """Returned as the webhook response: Telegram then calls the method itself, from the bot the update came to."""
    return {"method": "sendMessage", "chat_id": chat_id, "text": text} | ({"reply_markup": markup} if markup else {})


@router.get("/link")
def get_client_telegram_link(
    auth: AuthDep,
    bookings: BookingDep,
    clients: ClientsDep,
    credentials: CredentialsDep,
    client_id: int | None = None,
    token: str | None = None,
    ot_session: Annotated[str | None, Cookie()] = None,
) -> ClientTelegramLinkOut:
    """Returns a deep link to bind a client's Telegram chat: either by public booking `token` or by `client_id`
    for the signed-in organization owner."""
    if token is not None:
        client = bookings.get(token).record.client
    else:
        org = auth.user_from_token(ot_session).organization
        if client_id is None:
            raise DomainError("Укажите клиента или токен записи")
        client = clients.get(org.id, client_id)
    url = client_telegram_link(credentials, client.organization_id, client.id)
    if url is None:
        raise DomainError("Telegram-бот не настроен")
    return ClientTelegramLinkOut(url=url, telegram_linked=client.telegram_chat_id is not None)


@router.post("/{bot_id}")
def webhook(
    bot_id: str,
    update: dict[str, Any],
    session: SessionDep,
    credentials: CredentialsDep,
    clients: ClientsDep,
    engine: EngineDep,
    bookings: BookingDep,
    secret: Annotated[str, Header(alias="X-Telegram-Bot-Api-Secret-Token")] = "",
) -> dict[str, Any]:
    """The shared OnTime bot or a business's own bot. `/start o_<token>` links the owner, `/start c_<token>` a client;
    otherwise the client shares their phone contact. A linked client is offered marketing messages; «Отписаться» under
    a marketing message unsubscribes; «Подтвердить» and «Отклонить» under a new record decide it. Any other text goes
    to the organization's «Входящее сообщение Telegram» workflows."""
    if shared_bot_id and bot_id == shared_bot_id:
        org_id, expected = None, settings.telegram_webhook_secret
    elif found := credentials.find("telegram_bot", bot_id):
        org_id, expected = found[0], found[1]["webhook_secret"]
    else:
        raise NotFound
    if not expected or not compare_digest(secret, expected):
        raise Unauthorized

    if query := update.get("callback_query"):
        answer = {"method": "answerCallbackQuery", "callback_query_id": query["id"]}  # stops the button's spinner
        action, _, target = query.get("data", "").partition(":")
        if target.isdigit() and action in DECISIONS:
            answer["text"] = decide(action, int(target), query["from"]["id"], session, bookings)
        elif target.isdigit():
            match = {"organization_id": int(target), "telegram_chat_id": query["from"]["id"]}
            if action == "unsubscribe":
                clients.unsubscribe(**match)
                answer["text"] = "Вы отписались от рассылки"
            elif action == "subscribe":
                clients.consent(**match)
                answer["text"] = "Готово! Будем присылать акции и новости"
        return answer
    message = update.get("message")
    if not message:
        return {}
    chat_id = message["chat"]["id"]

    if contact := message.get("contact"):
        if contact.get("user_id") != message["from"]["id"]:
            return reply(chat_id, "Отправьте свой номер кнопкой «Поделиться номером».", ASK_PHONE)
        phone = "+" + re.sub(r"\D", "", contact["phone_number"])
        if not re.fullmatch(r"\+[0-9]{11,15}", phone):
            return reply(chat_id, "Не удалось распознать номер телефона.")
        name = " ".join(filter(None, [contact["first_name"], contact.get("last_name")]))
        if clients.link_telegram(org_id, phone, name, chat_id):
            linked = clients.by_chat(org_id, chat_id)  # on the shared bot: the organization `ask_ai` answers for
            assert linked is not None
            return reply(chat_id, f"{LINKS['c'][2]}\n\n{OFFER_MARKETING}", offer_marketing(linked.organization_id))
        return reply(chat_id, "Записей с этим номером пока нет. После записи отправьте номер ещё раз.")

    text = message.get("text", "")
    command, _, payload = text.partition(" ")
    if command != "/start":
        return ask_ai(bot_id, org_id, chat_id, text, clients, engine)
    kind, _, token = payload.partition("_")
    if kind not in LINKS:
        return reply(chat_id, "Чтобы получать уведомления о записях, поделитесь номером телефона.", ASK_PHONE)
    entity, chat_field, text = LINKS[kind]
    data = telegram_signers[kind].loads(token)
    record = session.get(entity, data[kind]) if data else None
    if record is None or (isinstance(record, Client) and record.deleted_at is not None):
    if not data:
        return reply(chat_id, "Ссылка недействительна. Откройте её заново из OnTime.")
    if kind == "c":
        linked_client = clients.link_telegram_by_id(data["c"], chat_id, org_id=org_id)
        if linked_client is None:
            return reply(chat_id, "Ссылка недействительна. Откройте её заново из OnTime.")
        if linked_client.marketing_consent_at is not None and linked_client.unsubscribed_at is None:
            return reply(chat_id, text)
        return reply(chat_id, f"{text}\n\n{OFFER_MARKETING}", offer_marketing(linked_client.organization_id))
    record = session.get(entity, data[kind])
    if record is None:
        return reply(chat_id, "Ссылка недействительна. Откройте её заново из OnTime.")
    setattr(record, chat_field, chat_id)
    session.commit()
    return reply(chat_id, text)


DECISIONS = {"confirm": "Запись подтверждена", "decline": "Заявка отклонена"}


def decide(action: str, record_id: int, chat_id: int, session: Session, bookings: BookingService) -> str:
    """Only the owner's linked chat decides; the answer is shown under the button."""
    record = session.get(Record, record_id)
    if record is None:
        return "Заявка уже закрыта: клиент отменил её или истёк срок подтверждения"
    org = session.get_one(Organization, record.staff.organization_id)
    if org.owner_telegram_chat_id != chat_id:
        return "Подтверждать заявки может только владелец"
    try:
        (bookings.confirm if action == "confirm" else bookings.decline)(org, record_id)
    except DomainError as error:
        return str(error)
    return DECISIONS[action]


def ask_ai(
    bot_id: str, org_id: int | None, chat_id: int, text: str, clients: ClientService, engine: WorkflowEngine
) -> dict[str, Any]:
    """The shared bot answers for the organization of the chat's latest contact; strangers are asked for a phone."""
    if not text or text.startswith("/"):
        return {}
    client = clients.by_chat(org_id, chat_id)
    if org_id is None:
        if client is None:
            return reply(chat_id, "Чтобы получать уведомления о записях, поделитесь номером телефона.", ASK_PHONE)
        org_id = client.organization_id
    key = (bot_id, chat_id)
    with chats_lock:
        history = chats.get(key, [])
    contact = ClientData(client.name, client.phone or "") if client else None
    answer = engine.answer(TelegramMessage(org_id, chat_id, history, text, contact))
    if answer is None:  # no published workflow answers, or its run failed (shown in the owner's executions)
        return {}
    turns = [*history, {"role": "user", "content": text}, {"role": "assistant", "content": answer}]
    with chats_lock:
        chats[key] = turns[-HISTORY_TURNS:]
    return reply(chat_id, answer)
