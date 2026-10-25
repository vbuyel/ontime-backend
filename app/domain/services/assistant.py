import json
from collections.abc import Callable
from datetime import UTC, date, datetime, time
from typing import Annotated, Any

from babel.dates import format_datetime
from babel.numbers import format_decimal
from pydantic import AwareDatetime, BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from app.domain.booking import ClientData
from app.domain.clock import MINSK
from app.domain.entities import CallbackRequest, Organization, Service
from app.domain.errors import DomainError
from app.domain.links import Links
from app.domain.ports import LLMClient
from app.domain.services.booking import BookingService
from app.domain.services.waitlist import WaitlistService

MAX_STEPS = 6
SPOKEN = "EEEE, d MMMM y 'года', HH:mm"
GAVE_UP = "Не получилось разобраться с запросом. Оставьте имя и телефон — администратор вам перезвонит."

Phone = Annotated[str, Field(pattern=r"^\+[0-9]{11,15}$")]
Name = Annotated[str, Field(min_length=1)]


class ListStaff(BaseModel):
    """Мастера, которые оказывают услугу."""

    service_id: int


class FindSlots(BaseModel):
    """Свободное время на услугу в дату. Без staff_id — у любого мастера."""

    service_id: int
    date: date
    staff_id: int | None = None


class Book(BaseModel):
    """Записывает клиента. staff_id и starts_at — ровно как в find_slots."""

    service_id: int
    staff_id: int
    starts_at: AwareDatetime
    name: Name
    phone: Phone


class JoinWaitlist(BaseModel):
    """Лист ожидания: сообщим клиенту, если в этот день в указанном окне освободится время."""

    service_id: int
    date: date
    time_from: time
    time_to: time
    name: Name
    phone: Phone
    staff_id: int | None = None


class RequestCallback(BaseModel):
    """Передать вопрос живому администратору: он перезвонит клиенту."""

    name: Name
    phone: Phone
    note: str = Field(min_length=1, description="Суть вопроса")


TOOLS: dict[str, type[BaseModel]] = {
    "list_staff": ListStaff,
    "find_slots": FindSlots,
    "book": Book,
    "join_waitlist": JoinWaitlist,
    "request_callback": RequestCallback,
}
SCHEMAS = [
    {
        "type": "function",
        "function": {"name": name, "description": model.__doc__, "parameters": model.model_json_schema()},
    }
    for name, model in TOOLS.items()
]

PROMPT = """Ты — виртуальный администратор «{name}». Сейчас {now} (Минск, UTC+3).

Услуги (id: название — длительность, цена):
{services}

О нас:
{knowledge}
{client}
Правила:
- Отвечай только о «{name}» и записи сюда. На другие темы вежливо откажись.
- Отвечай кратко, 1–3 предложения, без markdown: ответы читаются вслух.
- id услуг и мастеров — только для инструментов. Никогда не называй их клиенту и не спрашивай: называй услуги \
и мастеров по названию и имени.
- Время ищи через find_slots; предлагай 2–4 варианта. Даты передавай в инструменты как YYYY-MM-DD.
- Клиенту называй даты только словами, как в поле when: «в понедельник, 26 октября, в 10:00». \
Никогда не пиши даты цифрами.
- Номер телефона клиент может назвать в любом виде (80 29…, 29…, +375…): сам приведи белорусский номер \
к +375 и 9 цифрам. Не называй клиенту формат номера и не показывай шаблоны.
- Перед записью узнай имя и телефон, повтори услугу, мастера, дату и время и спроси согласие \
на обработку персональных данных. Записывай (book) только после «да».
- После записи скажи, что «{name}» подтвердит заявку до confirm_by и пришлёт уведомление, и дай ссылку link: \
по ней запись можно отменить или перенести.
- Нет подходящего времени — предложи лист ожидания (join_waitlist).
- Не можешь помочь — предложи обратный звонок администратора (request_callback)."""

KNOWN_CLIENT = "\nКлиент: {name}, телефон {phone}. Не спрашивай имя и телефон повторно.\n"


def describe(service: Service) -> str:
    return (
        f"{service.id}: {service.title} — {service.duration_min} мин, {format_decimal(service.price, locale='ru')} BYN"
    )


class AssistantTools:
    """The agent's hands: every tool delegates to an existing service."""

    def __init__(self, session: Session, bookings: BookingService, waitlist: WaitlistService, links: Links) -> None:
        self.session = session
        self.bookings = bookings
        self.waitlist = waitlist
        self.links = links

    def call(self, org: Organization, name: str, arguments: str) -> dict[str, Any]:
        """Runs one tool; any failure becomes an `error` the model can read and recover from."""
        if name not in TOOLS:
            return {"error": f"Неизвестный инструмент: {name}"}
        try:
            return getattr(self, name)(org, TOOLS[name].model_validate_json(arguments or "{}"))
        except ValidationError as error:
            return {"error": f"Неверные параметры: {error}"}
        except DomainError as error:
            return {"error": str(error)}

    def list_staff(self, org: Organization, args: ListStaff) -> dict[str, Any]:
        return {"staff": [{"id": m.id, "name": m.name} for m in self.bookings.staff(org, args.service_id)]}

    def find_slots(self, org: Organization, args: FindSlots) -> dict[str, Any]:
        slots = self.bookings.slots(org, args.service_id, args.staff_id, args.date)
        return {
            "slots": [
                {
                    "staff_id": s.staff_id,
                    "starts_at": s.starts_at.astimezone(MINSK).isoformat(),
                    "when": format_datetime(s.starts_at, SPOKEN, tzinfo=MINSK, locale="ru"),
                }
                for s in slots
            ]
        }

    def book(self, org: Organization, args: Book) -> dict[str, Any]:
        token = self.bookings.book(
            org, args.service_id, args.staff_id, args.starts_at, ClientData(args.name, args.phone)
        )
        record = self.bookings.get(token).record
        confirm_by = format_datetime(record.confirm_by, SPOKEN, tzinfo=MINSK, locale="ru")
        return {"status": "awaiting_confirmation", "confirm_by": confirm_by, "link": self.links.record_page(token)}

    def join_waitlist(self, org: Organization, args: JoinWaitlist) -> dict[str, Any]:
        today = datetime.now(UTC).astimezone(MINSK).date()
        contacts = ClientData(args.name, args.phone)
        self.waitlist.join(
            org.id, args.service_id, args.staff_id, args.date, args.time_from, args.time_to, contacts, today
        )
        return {"status": "ok"}

    def request_callback(self, org: Organization, args: RequestCallback) -> dict[str, Any]:
        self.session.add(CallbackRequest(organization_id=org.id, **args.model_dump()))
        self.session.commit()
        return {"status": "ok"}


class AssistantAgent:
    """Stateless tool-calling loop: the caller passes the whole chat history with each message."""

    def __init__(
        self, llm: LLMClient, tools: AssistantTools, now: Callable[[], datetime] = lambda: datetime.now(UTC)
    ) -> None:
        self.llm = llm
        self.tools = tools
        self.now = now

    def reply(
        self, org: Organization, history: list[dict[str, str]], user_text: str, client: ClientData | None = None
    ) -> str:
        """`client` is who is writing, when the channel already knows it (a Telegram chat linked to a contact)."""
        system = self.prompt(org, client)
        messages = [{"role": "system", "content": system}, *history, {"role": "user", "content": user_text}]
        for _ in range(MAX_STEPS):
            answer = self.llm.chat(messages, SCHEMAS)
            if not answer.tool_calls:
                return answer.text or GAVE_UP
            messages.append(answer.message)
            for call in answer.tool_calls:
                result = self.tools.call(org, call.name, call.arguments)
                messages.append(
                    {"role": "tool", "tool_call_id": call.id, "content": json.dumps(result, ensure_ascii=False)}
                )
        return GAVE_UP

    def prompt(self, org: Organization, client: ClientData | None) -> str:
        services = self.tools.bookings.services(org)
        return PROMPT.format(
            name=org.name,
            now=format_datetime(self.now(), "EEEE, d MMMM y 'года' (yyyy-MM-dd), HH:mm", tzinfo=MINSK, locale="ru"),
            services="\n".join(map(describe, services)) or "Онлайн-запись не подключена",
            knowledge=org.knowledge or "—",
            client=KNOWN_CLIENT.format(name=client.name, phone=client.phone) if client else "",
        )
