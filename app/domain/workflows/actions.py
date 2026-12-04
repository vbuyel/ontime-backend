from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.domain.booking import ClientData
from app.domain.clock import MINSK
from app.domain.entities import Client, Record
from app.domain.ports import Message, Recipient
from app.domain.services.clients import ClientService
from app.domain.services.waitlist import WaitlistService
from app.domain.workflows.nodes import Node, RunContext, Skip, Wait

Template = Field(min_length=1, title="Текст", json_schema_extra={"format": "template"})


class Text(BaseModel):
    text: str = Template


class Letter(BaseModel):
    subject: str = Field(min_length=1, title="Тема", json_schema_extra={"format": "template"})
    text: str = Template


def marketing_skip(ctx: RunContext, client: Client | None) -> Skip | None:
    """Why a marketing message must not go to this client, None when it may."""
    if client is None or client.marketing_consent_at is None:
        return Skip("Клиент не давал согласия на рассылку")
    if client.blocked_at is not None:
        return Skip("Клиент заблокирован")
    if client.unsubscribed_at is not None:
        return Skip("Клиент отписался от рассылки")
    if ctx.broadcasts_today() >= ctx.org.daily_broadcast_limit:
        return Skip("Дневной лимит рассылки исчерпан")
    return None


class SendTelegram(Node):
    key = "send_telegram"
    title = "Отправить Telegram"
    kind = "action"
    params_schema = Text
    credential = "telegram_bot"

    def run(self, ctx: RunContext, params: Text) -> dict[str, Any] | Skip:
        if ctx.test:  # the owner linked their Telegram on the shared OnTime bot
            chat_id, sender = ctx.org.owner_telegram_chat_id, None
            if chat_id is None:
                return Skip("Тест: подключите свой Telegram в «Настройках», чтобы получать тестовые сообщения")
        else:
            client = ctx.client()
            if client is None or client.telegram_chat_id is None:
                return Skip("Клиент не подключил Telegram")
            if ctx.marketing and (skip := marketing_skip(ctx, client)):
                return skip
            chat_id, sender = client.telegram_chat_id, ctx.sender("telegram_bot")
        buttons = [("Отписаться", f"unsubscribe:{ctx.org.id}")] if ctx.marketing else None
        message = Message(ctx.org.name, ctx.render(params.text), buttons)
        ctx.toolbox.telegram.send(sender, Recipient(telegram_chat_id=chat_id), message)
        return {"sent_to": chat_id}


class SendEmail(Node):
    """From the organization's own mail server if connected; replies go to the owner."""

    key = "send_email"
    title = "Отправить Email"
    kind = "action"
    params_schema = Letter
    credential = "smtp"

    def run(self, ctx: RunContext, params: Letter) -> dict[str, Any] | Skip:
        client = ctx.client()
        address = ctx.org.owner.email if ctx.test else ctx.value("client.email") or (client and client.email)
        if not address:
            return Skip("У клиента нет email")
        text = ctx.render(params.text)
        if ctx.marketing and not ctx.test:
            if skip := marketing_skip(ctx, client):
                return skip
            assert client is not None  # marketing_skip passed
            text += f"\n\nОтписаться от рассылки: {ctx.toolbox.links.unsubscribe(client)}"
        message = Message(ctx.render(params.subject), text, reply_to=ctx.org.owner.email)
        ctx.toolbox.email.send(ctx.sender("smtp"), Recipient(email=address), message)
        return {"sent_to": address}


class NotifyOwner(Node):
    """To the owner's Telegram (linked on the shared OnTime bot) once it is linked, otherwise to the owner's email."""

    key = "notify_owner"
    title = "Написать Вам (владельцу)"
    kind = "action"
    params_schema = Text

    def run(self, ctx: RunContext, params: Text) -> dict[str, Any]:
        message = Message(f"OnTime: {ctx.org.name}", ctx.render(params.text))
        if ctx.org.owner_telegram_chat_id:
            ctx.toolbox.telegram.send(None, Recipient(telegram_chat_id=ctx.org.owner_telegram_chat_id), message)
        else:
            ctx.toolbox.email.send(None, Recipient(email=ctx.org.owner.email), message)
        return {}


class RequestConfirmation(Node):
    """Asks the owner to confirm the run's record: «Подтвердить» and «Отклонить» buttons in the owner's Telegram once it
    is linked, otherwise an email with the link to the cabinet's «Заявки»."""

    key = "request_confirmation"
    title = "Запросить подтверждение"
    kind = "action"
    params_schema = Text

    def run(self, ctx: RunContext, params: Text) -> dict[str, Any] | Skip:
        record_id = ctx.value("record_id")
        record = ctx.session.get(Record, record_id) if record_id else None
        if not ctx.test and (record is None or record.confirmed_at is not None):
            return Skip("Работает только с новой записью, которая ждёт подтверждения")
        text, title = ctx.render(params.text), f"OnTime: {ctx.org.name}"
        if ctx.org.owner_telegram_chat_id:
            buttons = [("Подтвердить", f"confirm:{record_id}"), ("Отклонить", f"decline:{record_id}")]
            recipient = Recipient(telegram_chat_id=ctx.org.owner_telegram_chat_id)
            ctx.toolbox.telegram.send(None, recipient, Message(title, text, buttons))
        else:
            letter = Message(title, f"{text}\n\nПодтвердить или отклонить: {ctx.toolbox.links.requests()}")
            ctx.toolbox.email.send(None, Recipient(email=ctx.org.owner.email), letter)
        return {}


class NotifyWaitlist(Node):
    """Every client waiting for the freed time gets a link that opens the booking page on it, by Telegram if linked,
    otherwise by email. Only the first of them gets it."""

    key = "notify_waitlist"
    title = "Пригласить из листа ожидания"
    kind = "action"
    params_schema = Letter

    def run(self, ctx: RunContext, params: Letter) -> dict[str, Any] | Skip:
        slot = ctx.value("slot")
        if slot is None:
            return Skip("Работает только со сценарием «Освободилось время»")
        starts_at = datetime.fromisoformat(slot["starts_at"])
        local = starts_at.astimezone(MINSK)
        waitlist = WaitlistService(ctx.session, ClientService(ctx.session))
        notified = []
        for entry in waitlist.matches(ctx.org.id, slot["service_id"], slot["staff_id"], starts_at):
            client = entry.client
            link = ctx.toolbox.links.booking(
                ctx.org,
                service=str(slot["service_id"]),
                staff=str(slot["staff_id"]),
                date=local.date().isoformat(),
                time=local.strftime("%H:%M"),
            )
            text = ctx.render(params.text, client={"name": client.name, "phone": client.phone}, booking_link=link)
            if client.telegram_chat_id is not None:
                recipient = Recipient(telegram_chat_id=client.telegram_chat_id)
                ctx.toolbox.telegram.send(ctx.sender("telegram_bot"), recipient, Message(ctx.org.name, text))
            elif client.email:
                letter = Message(ctx.render(params.subject), text, reply_to=ctx.org.owner.email)
                ctx.toolbox.email.send(ctx.sender("smtp"), Recipient(email=client.email), letter)
            else:
                continue
            notified.append(client.phone)
        if not notified:
            return Skip("Никто не ждёт это время")
        return {"notified": notified}


class AiReply(Node):
    """Answers the trigger's message with the AI administrator, which can find time, book and add to the waitlist."""

    key = "ai_reply"
    title = "Ответ AI-администратора"
    kind = "action"
    outputs = ["reply"]

    def run(self, ctx: RunContext, params: BaseModel) -> dict[str, Any] | Skip:
        text = ctx.value("message.text")
        if not text:
            return Skip("Работает только со сценариями входящих сообщений")
        name, phone = ctx.value("client.name"), ctx.value("client.phone")
        client = ClientData(name, phone) if name and phone else None
        reply = ctx.toolbox.assistant(ctx.session).reply(ctx.org, ctx.value("history") or [], text, client)
        return {"reply": reply}


OPERATORS = {
    "filled": ("заполнено", lambda actual, _: actual not in (None, "")),
    "empty": ("пусто", lambda actual, _: actual in (None, "")),
    "equals": ("равно", lambda actual, expected: str(actual) == expected),
    "not_equals": ("не равно", lambda actual, expected: str(actual) != expected),
    "contains": ("содержит", lambda actual, expected: expected.lower() in str(actual or "").lower()),
}


class Check(BaseModel):
    field: str = Field(min_length=1, title="Поле", json_schema_extra={"format": "variable"})
    operator: Literal["filled", "empty", "equals", "not_equals", "contains"] = Field(
        title="Условие", json_schema_extra={"enumNames": [label for label, _ in OPERATORS.values()]}
    )
    value: str = Field("", title="Значение")


class Condition(Node):
    """When it holds, the run takes the `then` branch and ends there; otherwise it goes on down the main chain."""

    key = "if"
    title = "Условие"
    kind = "logic"
    params_schema = Check

    def run(self, ctx: RunContext, params: Check) -> dict[str, Any]:
        return {"passed": OPERATORS[params.operator][1](ctx.value(params.field), params.value)}


UNITS = {"minutes": "минут", "hours": "часов", "days": "дней"}


class Pause(BaseModel):
    amount: int = Field(1, ge=1, le=365 * 24 * 60, title="Сколько")
    unit: Literal["minutes", "hours", "days"] = Field(
        "hours", title="Единица", json_schema_extra={"enumNames": list(UNITS.values())}
    )


class Delay(Node):
    key = "delay"
    title = "Задержка"
    kind = "logic"
    params_schema = Pause

    def run(self, ctx: RunContext, params: Pause) -> Wait:
        return Wait(ctx.now + timedelta(**{params.unit: params.amount}))
