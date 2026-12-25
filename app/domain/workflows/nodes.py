from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime, time
from functools import lru_cache
from typing import Any, ClassVar

from jinja2 import StrictUndefined
from jinja2.sandbox import SandboxedEnvironment
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.domain.appointment_text import appointments
from app.domain.booking import RecordData
from app.domain.clock import MINSK
from app.domain.entities import Client, Organization, Workflow, WorkflowRun, WorkflowRunStep, WorkflowVersion
from app.domain.events import EventBus
from app.domain.links import Links
from app.domain.ports import CalendarEvent, CalendarSync, LLMClient, Notifier, SenderCredential
from app.domain.services.assistant import AssistantAgent, AssistantTools
from app.domain.services.booking import BookingService
from app.domain.services.calendar_sync import CalendarSyncService
from app.domain.services.clients import ClientService
from app.domain.services.credentials import CredentialService
from app.domain.services.waitlist import WaitlistService
from app.domain.workflows._messages import Field, MessagePlan

# a variable that is not passed in (or blocked by the sandbox) fails the step instead of rendering as ""
templates = SandboxedEnvironment(undefined=StrictUndefined, autoescape=False)


# Bound both the number and the size of cached plans for owner-supplied text.
MAX_CACHED_LENGTH = 4096


@lru_cache(maxsize=128)
def _message(source: str) -> MessagePlan | None:
    return MessagePlan.compile(templates.parse(source))


@lru_cache(maxsize=256)
def _cached_field(path: str) -> Field:
    return Field(path)


def _field(path: str) -> Field:
    return _cached_field(path) if len(path) <= MAX_CACHED_LENGTH else Field(path)


@dataclass(frozen=True)
class Toolbox:
    calendar: CalendarSync
    credentials: CredentialService
    email: Notifier
    telegram: Notifier
    links: Links
    llm: LLMClient
    bus: EventBus

    def assistant(self, session: Session) -> AssistantAgent:
        clients = ClientService(session)
        calendars = CalendarSyncService(session, self.calendar, self.credentials, self.bus)
        bookings = BookingService(session, calendars, clients, self.links, self.bus)
        return AssistantAgent(
            self.llm, AssistantTools(session, bookings, WaitlistService(session, clients), self.links)
        )


@dataclass
class RunContext:
    session: Session
    org: Organization
    variables: dict[str, Any]
    now: datetime
    toolbox: Toolbox
    marketing: bool = False  # client messages need consent and count towards the daily cap
    test: bool = False  # «Тестовый запуск»: client messages go to the owner

    def render(self, template: str, **extra: Any) -> str:
        """`extra` overrides variables for one recipient, e.g. their own `client`."""
        if len(template) <= MAX_CACHED_LENGTH and (plan := _message(template)) is not None:
            result = plan.render(self.variables, extra)
            if result is not None:
                return result
        return templates.from_string(template).render(self.variables | extra)

    def value(self, path: str) -> Any:
        """`client.email` → the variable, None if any part is missing."""
        return _field(path).read(self.variables)

    def matches(self, path: str, operator: str, expected: str) -> bool:
        return _field(path).test(self.variables, operator, expected)

    def sender(self, kind: str) -> SenderCredential | None:
        """The organization's own bot (`telegram_bot`) or mail server (`smtp`); None = OnTime's shared one."""
        return self.toolbox.credentials.own(self.org.id, kind)

    def broadcasts_today(self) -> int:
        """Marketing messages the organization sent since midnight in Minsk (client sends log a `sent_to`)."""
        from app.domain.workflows.registry import TRIGGERS  # the registry imports every node module

        midnight = datetime.combine(self.now.astimezone(MINSK).date(), time(), MINSK)
        return self.session.scalar(
            select(func.count())
            .select_from(WorkflowRunStep)
            .join(WorkflowRun)
            .join(WorkflowVersion)
            .join(Workflow, Workflow.id == WorkflowVersion.workflow_id)
            .where(
                Workflow.organization_id == self.org.id,
                WorkflowVersion.trigger_key.in_([key for key, trigger in TRIGGERS.items() if trigger.marketing]),
                WorkflowRunStep.status == "success",
                WorkflowRunStep.output.has_key("sent_to"),
                WorkflowRunStep.at >= midnight,
            )
        )

    def client(self) -> Client | None:
        """The OnTime contact of the run's client (by phone), if there is one."""
        phone = self.value("client.phone")
        return (
            self.session.scalar(select(Client).filter_by(organization_id=self.org.id, phone=phone)) if phone else None
        )


@dataclass(frozen=True)
class Wait:
    """Pause the run until this moment; the minute `Tick` resumes it."""

    until: datetime


@dataclass(frozen=True)
class Skip:
    """The step did nothing (e.g. the client has no Telegram); the run goes on."""

    reason: str


@dataclass(frozen=True)
class Fire:
    """One run a trigger starts. `at` delays the first step; `dedupe_key` makes a second identical run a no-op."""

    data: dict[str, Any]
    dedupe_key: str | None = None
    at: datetime | None = None


class NoParams(BaseModel):
    pass


class Node(ABC):
    key: ClassVar[str]
    title: ClassVar[str]  # shown in the node panel
    kind: ClassVar[str]  # 'trigger' | 'action' | 'logic'
    params_schema: ClassVar[type[BaseModel]] = NoParams  # drives the side-panel form
    outputs: ClassVar[list[str]] = []  # variables it adds, shown in the field picker
    credential: ClassVar[str | None] = None  # the credential kind it sends with, if the organization connected one

    @abstractmethod
    def run(self, ctx: RunContext, params: BaseModel) -> dict[str, Any] | Wait | Skip:
        """A failure is raised; DomainError messages are shown to the owner as they are."""


class TriggerNode(Node):
    kind = "trigger"
    events: ClassVar[tuple[type, ...]] = ()
    marketing: ClassVar[bool] = False  # «Не приходил N дней», «Расписание»
    sample: ClassVar[dict[str, Any]]  # trigger data of a test run

    def run(self, ctx: RunContext, params: BaseModel) -> dict[str, Any]:
        raise NotImplementedError("Triggers start runs; they are not steps")

    @abstractmethod
    def match(self, ctx: RunContext, event: Any, params: BaseModel) -> list[Fire]:
        """`ctx` has no run variables yet; time triggers use it to read the organization's clients."""

    def still_valid(self, ctx: RunContext, data: dict[str, Any]) -> bool:
        """Checked before a waiting run resumes."""
        return True


COMMON_OUTPUTS = ["org.name", "booking_link"]
RECORD_OUTPUTS = [
    "client.name",
    "client.phone",
    "client.email",
    "record.date",
    "record.time",
    "record.confirm_by",
    "service.title",
    "master.name",
    "cancel_link",
    *COMMON_OUTPUTS,
]


FREED_OUTPUTS = ["client.name", "record.date", "record.time", "service.title", "master.name", *COMMON_OUTPUTS]


CONFLICT_OUTPUTS = [
    "event.title",
    "event.date",
    "event.time",
    "client.name",
    "client.phone",
    "record.date",
    "record.time",
    "service.title",
    "master.name",
    *COMMON_OUTPUTS,
]


MESSAGE_OUTPUTS = ["message.text", *COMMON_OUTPUTS]


def utc_iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat()


def moment(at: datetime) -> str:
    return appointments.moment(at)


def shown(record: RecordData) -> dict[str, Any]:
    """Only unconfirmed visits carry a confirmation deadline."""
    return appointments.shown(record)


def record_data(record: RecordData) -> dict[str, Any]:
    """UTC timestamps identify a booking even when its displayed date differs."""
    return appointments.record_data(record)


def freed_data(record: RecordData) -> dict[str, Any]:
    """A waitlist run exposes the freed slot without the previous client's data."""
    return appointments.freed_data(record)


def conflict_data(event: CalendarEvent, record: RecordData) -> dict[str, Any]:
    return appointments.conflict_data(event, record)
