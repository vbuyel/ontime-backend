import threading
from collections.abc import Callable, Mapping
from functools import cache
from typing import Annotated

from fastapi import Cookie, Depends
from sqlalchemy.orm import Session

from app.adapters.db import SessionLocal, get_session
from app.adapters.dev_google import DevCalendar, DevGoogleConnector, DevPersonalCalendar
from app.adapters.email_smtp import SmtpConnector, SmtpNotifier
from app.adapters.fernet_vault import FernetVault
from app.adapters.google_calendar import GoogleCalendar, GoogleConnector
from app.adapters.llm_openai_compat import OpenAICompatLLM
from app.adapters.nalog_registry import NalogRegistry
from app.adapters.speech import EdgeTTS, WhisperSTT
from app.adapters.telegram_bot import TelegramBot, TelegramConnector
from app.adapters.tokens import CompactSigner, ItsDangerousSigner, SealedSigner
from app.config import settings
from app.domain.entities import Organization, User
from app.domain.errors import Forbidden
from app.domain.events import (
    CalendarConflict,
    EventBus,
    RecordCancelled,
    RecordChanged,
    RecordConfirmed,
    RecordCreated,
    RecordDeclined,
    Tick,
)
from app.domain.links import Links
from app.domain.ports import (
    CalendarSync,
    CompanyRegistry,
    CredentialConnector,
    CredentialVault,
    LLMClient,
    Notifier,
    OAuthConnector,
    PersonalCalendar,
    SpeechToText,
    TextToSpeech,
)
from app.domain.services.analytics import AnalyticsService
from app.domain.services.assistant import AssistantAgent
from app.domain.services.auth import AuthService
from app.domain.services.booking import BookingService
from app.domain.services.cabinet_access import CabinetAccess, user_organization
from app.domain.services.calendar_sync import CalendarSyncService
from app.domain.services.catalog import CatalogService
from app.domain.services.clients import ClientService
from app.domain.services.credentials import CredentialService
from app.domain.services.organizations import OrganizationService
from app.domain.services.personal_calendar import PersonalCalendarService
from app.domain.services.platform_calendar import PlatformCalendar
from app.domain.services.usage import UsageService
from app.domain.services.waitlist import WaitlistService
from app.domain.services.workflows import WorkflowService
from app.domain.workflows.engine import WorkflowEngine
from app.domain.workflows.nodes import Toolbox

SESSION_COOKIE = "ot_session"

registry = NalogRegistry()
email = SmtpNotifier(
    settings.smtp_host, settings.smtp_port, settings.smtp_user, settings.smtp_password, settings.public_email_from
)
telegram = TelegramBot(settings.shared_bot_token)
# the webhook path of the shared bot; a business's own bot is routed by the id getMe returned when it was connected
shared_bot_id = settings.shared_bot_token.partition(":")[0]
llm = OpenAICompatLLM(settings.llm_base_url, settings.llm_api_key, settings.llm_model)
reset_signer = ItsDangerousSigner(settings.token_secret, salt="password-reset")
change_signer = SealedSigner(settings.token_secret, salt="login-change")
google_state_signer = ItsDangerousSigner(settings.token_secret, salt="google-oauth")
user_google_state_signer = ItsDangerousSigner(settings.token_secret, salt="user-google-oauth")
unsubscribe_signer = ItsDangerousSigner(settings.token_secret, salt="unsubscribe")
links = Links(settings.public_base_url, ItsDangerousSigner(settings.token_secret, salt="record"), unsubscribe_signer)
telegram_signers = {
    "o": CompactSigner(settings.token_secret, salt="telegram-org"),
    "c": CompactSigner(settings.token_secret, salt="telegram-client"),
}

bus = EventBus()
vault = FernetVault(settings.credentials_key)
google_callback = f"{settings.public_base_url}/api/integrations/google/callback"
google: OAuthConnector
calendar: CalendarSync
if settings.development_mode:
    google, calendar = DevGoogleConnector(google_callback), DevCalendar()
else:
    google = GoogleConnector(settings.google_client_id, settings.google_client_secret, google_callback)
    calendar = GoogleCalendar(google, f"{settings.public_base_url}/api/webhooks/google", settings.google_webhook_secret)
user_google_callback = f"{settings.public_base_url}/api/calendar/google/callback"
user_google: OAuthConnector
user_calendar: PersonalCalendar
if settings.development_mode:
    user_google, user_calendar = DevGoogleConnector(user_google_callback), DevPersonalCalendar()
else:
    user_google = GoogleConnector(
        settings.google_client_id,
        settings.google_client_secret,
        user_google_callback,
        scope="openid email https://www.googleapis.com/auth/calendar.events.owned",
    )
    user_calendar = GoogleCalendar(
        user_google, f"{settings.public_base_url}/api/webhooks/google", settings.google_webhook_secret
    )
connectors: dict[str, CredentialConnector] = {
    "telegram_bot": TelegramConnector(f"{settings.public_base_url}/api/telegram"),
    "google": google,
    "smtp": SmtpConnector(),
}


def telegram_link(kind: str, entity_id: int) -> str | None:
    """Deep link `t.me/<bot>?start=<kind>_<token>` that binds a chat to an organization (`o`) or a client (`c`)."""
    if not settings.shared_bot_username:
        return None
    token = telegram_signers[kind].dumps({kind: entity_id})
    return f"https://t.me/{settings.shared_bot_username}?start={kind}_{token}"


def get_registry() -> CompanyRegistry:
    return registry


def get_email() -> Notifier:
    return email


def get_telegram() -> Notifier:
    return telegram


def get_llm() -> LLMClient:
    return llm


def get_vault() -> CredentialVault:
    return vault


def get_connectors() -> Mapping[str, CredentialConnector]:
    return connectors


def get_google() -> OAuthConnector:
    return google


def get_calendar() -> CalendarSync:
    return calendar


def get_bus() -> EventBus:
    return bus


@cache
def get_stt() -> SpeechToText:
    return WhisperSTT(settings.whisper_model)


@cache
def get_tts() -> TextToSpeech:
    return EdgeTTS()


speech_loading = threading.Lock()  # concurrent first calls must not download the same model twice


def load_speech() -> tuple[SpeechToText, TextToSpeech]:
    with speech_loading:
        return get_stt(), get_tts()


def get_speech() -> Callable[[], tuple[SpeechToText, TextToSpeech]]:
    """Loading may download the models, so the voice socket calls this only after accepting the connection."""
    return load_speech


SessionDep = Annotated[Session, Depends(get_session)]


def get_auth(session: SessionDep, notifier: Annotated[Notifier, Depends(get_email)]) -> AuthService:
    return AuthService(session, notifier, reset_signer, change_signer, settings.jwt_secret, settings.public_base_url)


def get_workflows(session: SessionDep) -> WorkflowService:
    return WorkflowService(session)


def get_orgs(session: SessionDep, registry: Annotated[CompanyRegistry, Depends(get_registry)]) -> OrganizationService:
    return OrganizationService(session, registry, WorkflowService(session))


def get_clients(session: SessionDep) -> ClientService:
    return ClientService(session)


def get_usage(session: SessionDep) -> UsageService:
    return UsageService(session)


def get_credentials(
    session: SessionDep,
    vault: Annotated[CredentialVault, Depends(get_vault)],
    connectors: Annotated[Mapping[str, CredentialConnector], Depends(get_connectors)],
) -> CredentialService:
    return CredentialService(session, vault, connectors)


CredentialsDep = Annotated[CredentialService, Depends(get_credentials)]


def get_calendar_sync(
    session: SessionDep,
    calendar: Annotated[CalendarSync, Depends(get_calendar)],
    credentials: CredentialsDep,
    bus: Annotated[EventBus, Depends(get_bus)],
) -> CalendarSyncService:
    return CalendarSyncService(session, calendar, credentials, bus)


CalendarSyncDep = Annotated[CalendarSyncService, Depends(get_calendar_sync)]


def get_analytics(session: SessionDep, calendars: CalendarSyncDep) -> AnalyticsService:
    return AnalyticsService(session, calendars)


def get_booking(
    session: SessionDep, calendars: CalendarSyncDep, bus: Annotated[EventBus, Depends(get_bus)]
) -> BookingService:
    return BookingService(session, calendars, ClientService(session), links, bus)


def get_catalog(session: SessionDep) -> CatalogService:
    return CatalogService(session)


def get_waitlist(session: SessionDep) -> WaitlistService:
    return WaitlistService(session, ClientService(session))


def get_toolbox(
    calendar: Annotated[CalendarSync, Depends(get_calendar)],
    credentials: CredentialsDep,
    email: Annotated[Notifier, Depends(get_email)],
    telegram: Annotated[Notifier, Depends(get_telegram)],
    llm: Annotated[LLMClient, Depends(get_llm)],
    bus: Annotated[EventBus, Depends(get_bus)],
) -> Toolbox:
    return Toolbox(calendar, credentials, email, telegram, links, llm, bus)


def get_engine(session: SessionDep, toolbox: Annotated[Toolbox, Depends(get_toolbox)]) -> WorkflowEngine:
    return WorkflowEngine(session, toolbox)


def get_assistant(session: SessionDep, toolbox: Annotated[Toolbox, Depends(get_toolbox)]) -> AssistantAgent:
    """The browser voice channel talks to the agent directly; text channels reach it through workflows."""
    return toolbox.assistant(session)


def run_workflows(event: object) -> None:
    """The bus subscriber: events arrive outside any request, so the engine gets a session of its own."""
    with SessionLocal() as session:
        toolbox = get_toolbox(calendar, get_credentials(session, vault, connectors), email, telegram, llm, bus)
        get_engine(session, toolbox).on_event(event)


def close_waitlist(event: RecordCreated) -> None:
    """A client who booked stops waiting for that service and day."""
    with SessionLocal() as session:
        get_waitlist(session).close_for(event.org_id, event.record)


def sync_calendars(session: Session) -> CalendarSyncService:
    """For bus subscribers and scheduler jobs, which run outside any request."""
    return get_calendar_sync(session, calendar, get_credentials(session, vault, connectors), bus)


RECORD_EVENTS = (RecordCreated, RecordChanged, RecordCancelled, RecordConfirmed, RecordDeclined)
for event_type in (*RECORD_EVENTS, CalendarConflict, Tick):
    bus.subscribe(event_type, run_workflows)
bus.subscribe(RecordCreated, close_waitlist)

AuthDep = Annotated[AuthService, Depends(get_auth)]
OrgsDep = Annotated[OrganizationService, Depends(get_orgs)]
UsageDep = Annotated[UsageService, Depends(get_usage)]
ClientsDep = Annotated[ClientService, Depends(get_clients)]
WorkflowsDep = Annotated[WorkflowService, Depends(get_workflows)]
EngineDep = Annotated[WorkflowEngine, Depends(get_engine)]
AssistantDep = Annotated[AssistantAgent, Depends(get_assistant)]
GoogleDep = Annotated[OAuthConnector, Depends(get_google)]
BookingDep = Annotated[BookingService, Depends(get_booking)]
CatalogDep = Annotated[CatalogService, Depends(get_catalog)]
AnalyticsDep = Annotated[AnalyticsService, Depends(get_analytics)]
WaitlistDep = Annotated[WaitlistService, Depends(get_waitlist)]
SpeechDep = Annotated[Callable[[], tuple[SpeechToText, TextToSpeech]], Depends(get_speech)]


def current_user(auth: AuthDep, ot_session: Annotated[str | None, Cookie()] = None) -> User:
    return auth.user_from_token(ot_session)


CurrentUser = Annotated[User, Depends(current_user)]


def get_access(user: CurrentUser, session: SessionDep) -> CabinetAccess:
    return CabinetAccess(user, session)


Access = Annotated[CabinetAccess, Depends(get_access)]


def director_access(access: Access) -> CabinetAccess:
    access.require_director()
    return access


Director = Annotated[CabinetAccess, Depends(director_access)]


def current_org(user: CurrentUser) -> Organization:
    if user.role != "director":
        raise Forbidden()
    return user_organization(user)


CurrentOrg = Annotated[Organization, Depends(current_org)]


def get_platform_calendar(access: Access, booking: BookingDep) -> PlatformCalendar:
    return PlatformCalendar(access, booking)


PlatformCalendarDep = Annotated[PlatformCalendar, Depends(get_platform_calendar)]


def get_user_google() -> OAuthConnector:
    return user_google


def get_user_calendar() -> PersonalCalendar:
    return user_calendar


def get_user_calendar_service(
    session: SessionDep,
    connector: Annotated[OAuthConnector, Depends(get_user_google)],
    calendar: Annotated[PersonalCalendar, Depends(get_user_calendar)],
    vault: Annotated[CredentialVault, Depends(get_vault)],
) -> PersonalCalendarService:
    return PersonalCalendarService(session, connector, calendar, vault)


UserCalendarDep = Annotated[PersonalCalendarService, Depends(get_user_calendar_service)]


def poll_user_calendars(session: Session) -> None:
    get_user_calendar_service(session, user_google, user_calendar, vault).poll()
