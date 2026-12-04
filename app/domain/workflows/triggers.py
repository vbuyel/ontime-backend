from abc import abstractmethod
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.domain.booking import ClientData, RecordData
from app.domain.clock import MINSK
from app.domain.entities import Client, Record
from app.domain.events import (
    CalendarConflict,
    RecordCancelled,
    RecordChanged,
    RecordConfirmed,
    RecordCreated,
    RecordDeclined,
    TelegramMessage,
    Tick,
    WebChatMessage,
)
from app.domain.ports import CalendarEvent
from app.domain.services.clients import ClientService
from app.domain.workflows.nodes import (
    COMMON_OUTPUTS,
    CONFLICT_OUTPUTS,
    FREED_OUTPUTS,
    MESSAGE_OUTPUTS,
    RECORD_OUTPUTS,
    Fire,
    RunContext,
    TriggerNode,
    conflict_data,
    freed_data,
    record_data,
    utc_iso,
)

SAMPLE_CLIENT = ClientData("Анна Тестова", "+375290000000")
SAMPLE_START = datetime(2026, 1, 15, 12, tzinfo=UTC)
SAMPLE_RECORD = RecordData(
    0, SAMPLE_START, SAMPLE_START + timedelta(hours=1), 0, "Мария", 0, "Стрижка", SAMPLE_CLIENT, SAMPLE_START
)


class RecordTrigger(TriggerNode):
    outputs = RECORD_OUTPUTS
    sample = record_data(SAMPLE_RECORD)

    def match(self, ctx: RunContext, event: Any, params: Any) -> list[Fire]:
        return [self.fire(record_data(event.record), event.record, params)]

    def fire(self, data: dict[str, Any], record: RecordData, params: Any) -> Fire:
        return Fire(data, f"record:{record.id}")


class RecordCreatedTrigger(RecordTrigger):
    key = "record_created"
    title = "Новая запись"
    events = (RecordCreated,)


class RecordChangedTrigger(RecordTrigger):
    key = "record_changed"
    title = "Запись изменена"
    events = (RecordChanged,)

    def fire(self, data: dict[str, Any], record: RecordData, params: Any) -> Fire:
        return Fire(data, f"record:{record.id}:{data['starts_at']}")  # once per new time


class RecordCancelledTrigger(RecordTrigger):
    key = "record_cancelled"
    title = "Запись отменена"
    events = (RecordCancelled,)


class RecordConfirmedTrigger(RecordTrigger):
    key = "record_confirmed"
    title = "Запись подтверждена"
    events = (RecordConfirmed,)


class RecordDeclinedTrigger(RecordTrigger):
    """The owner declined the record or did not confirm it in time."""

    key = "record_declined"
    title = "Заявка отклонена"
    events = (RecordDeclined,)


class Hours(BaseModel):
    hours: int = Field(24, ge=1, le=24 * 30, title="Часов")


class VisitTimer(RecordTrigger):
    """A run at a moment relative to the visit, for confirmed records only. A moved record gets a new run; the engine
    skips the old one."""

    events = (RecordConfirmed, RecordChanged)
    params_schema = Hours

    def fire(self, data: dict[str, Any], record: RecordData, params: Hours) -> Fire:
        return Fire(data, f"record:{record.id}:{data['starts_at']}", self.at(record, timedelta(hours=params.hours)))

    @abstractmethod
    def at(self, record: RecordData, offset: timedelta) -> datetime: ...

    def still_valid(self, ctx: RunContext, data: dict[str, Any]) -> bool:
        record = ctx.session.get(Record, data["record_id"])
        return (
            record is not None
            and record.confirmed_at is not None
            and record.client.deleted_at is None
            and utc_iso(record.starts_at) == data["starts_at"]
        )


class BeforeVisit(VisitTimer):
    key = "before_visit"
    title = "За N ч до визита"

    def at(self, record: RecordData, offset: timedelta) -> datetime:
        return record.starts_at - offset


class AfterVisit(VisitTimer):
    key = "after_visit"
    title = "После визита (через N ч)"

    def at(self, record: RecordData, offset: timedelta) -> datetime:
        return record.ends_at + offset


class SlotFreed(TriggerNode):
    """A cancelled or declined upcoming record: its time is free again for the waitlist."""

    key = "slot_freed"
    title = "Освободилось время"
    events = (RecordCancelled, RecordDeclined)
    outputs = FREED_OUTPUTS
    sample = freed_data(SAMPLE_RECORD)

    def match(self, ctx: RunContext, event: RecordCancelled | RecordDeclined, params: Any) -> list[Fire]:
        record = event.record
        if record.starts_at <= datetime.now(UTC):
            return []
        return [Fire(freed_data(record), f"freed:{record.id}:{utc_iso(record.starts_at)}")]


class CalendarConflictTrigger(TriggerNode):
    """A master's own Google event over a record; the record is kept."""

    key = "calendar_conflict"
    title = "Пересечение Google-события с записью"
    events = (CalendarConflict,)
    outputs = CONFLICT_OUTPUTS
    sample = conflict_data(CalendarEvent("Личное", SAMPLE_RECORD.starts_at, SAMPLE_RECORD.ends_at), SAMPLE_RECORD)

    def match(self, ctx: RunContext, event: CalendarConflict, params: Any) -> list[Fire]:
        data = conflict_data(event.event, event.record)
        return [Fire(data, f"conflict:{event.record.id}:{data['event']['time']}:{event.event.title}")]


SAMPLE_QUESTION = {"message": {"text": "Сколько стоит стрижка?"}, "history": []}


class TelegramMessageTrigger(TriggerNode):
    """Runs while the bot's webhook waits: the «Ответ AI-администратора» step's reply goes back to the chat."""

    key = "telegram_message"
    title = "Входящее сообщение Telegram"
    events = (TelegramMessage,)
    outputs = ["client.name", "client.phone", *MESSAGE_OUTPUTS]
    sample = SAMPLE_QUESTION

    def match(self, ctx: RunContext, event: TelegramMessage, params: Any) -> list[Fire]:
        client = {"client": {"name": event.client.name, "phone": event.client.phone}} if event.client else {}
        return [Fire({"chat_id": event.chat_id, "message": {"text": event.text}, "history": event.history} | client)]


class WebChatMessageTrigger(TriggerNode):
    """Runs while the booking page waits: the «Ответ AI-администратора» step's reply is shown in the chat."""

    key = "web_chat_message"
    title = "Сообщение в веб-чате"
    events = (WebChatMessage,)
    outputs = MESSAGE_OUTPUTS
    sample = SAMPLE_QUESTION

    def match(self, ctx: RunContext, event: WebChatMessage, params: Any) -> list[Fire]:
        return [Fire({"message": {"text": event.text}, "history": event.history})]


def audience(ctx: RunContext) -> list[Client]:
    """The clients a broadcast may go to; the send steps check consent again, along with the daily cap."""
    return ClientService(ctx.session).audience(ctx.org.id)


def client_data(client: Client) -> dict[str, Any]:
    return {"client": {"name": client.name, "phone": client.phone, "email": client.email}}


class Broadcast(TriggerNode):
    """One run per consenting client, started by the minute `Tick`."""

    events = (Tick,)
    marketing = True
    outputs = ["client.name", "client.phone", "client.email", *COMMON_OUTPUTS]
    sample = {"client": {"name": SAMPLE_CLIENT.name, "phone": SAMPLE_CLIENT.phone, "email": None}}


class Days(BaseModel):
    days: int = Field(60, ge=1, le=365, title="Дней без визита")


class InactiveClients(Broadcast):
    """Daily at 11:00: clients whose last visit was N or more days ago, once per last visit."""

    key = "inactive_clients"
    title = "Не приходил N дней"
    params_schema = Days

    def match(self, ctx: RunContext, event: Tick, params: Days) -> list[Fire]:
        local = event.now.astimezone(MINSK)
        if f"{local:%H:%M}" != "11:00":
            return []
        since = event.now - timedelta(days=params.days)
        return [
            Fire(client_data(client), f"inactive:{client.phone}:{utc_iso(visit)}")
            for client, visit in ClientService(ctx.session).inactive(ctx.org.id, since)
        ]


WEEKDAYS = {
    "daily": "Каждый день",
    "mon": "Понедельник",
    "tue": "Вторник",
    "wed": "Среда",
    "thu": "Четверг",
    "fri": "Пятница",
    "sat": "Суббота",
    "sun": "Воскресенье",
}


class Moment(BaseModel):
    weekday: Literal["daily", "mon", "tue", "wed", "thu", "fri", "sat", "sun"] = Field(
        "daily", title="День", json_schema_extra={"enumNames": list(WEEKDAYS.values())}
    )
    time: str = Field("11:00", pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$", title="Время (ЧЧ:ММ)")


class Schedule(Broadcast):
    """Every consenting client, on the chosen day and time in Minsk."""

    key = "schedule"
    title = "Расписание"
    params_schema = Moment

    def match(self, ctx: RunContext, event: Tick, params: Moment) -> list[Fire]:
        local = event.now.astimezone(MINSK)
        day = list(WEEKDAYS)[1 + local.weekday()]
        if f"{local:%H:%M}" != params.time or params.weekday not in ("daily", day):
            return []
        return [
            Fire(client_data(client), f"schedule:{local:%Y-%m-%d %H:%M}:{client.phone}") for client in audience(ctx)
        ]
