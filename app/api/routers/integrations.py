from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter
from fastapi.responses import RedirectResponse

from app.api.deps import (
    CalendarSyncDep,
    CredentialsDep,
    CurrentOrg,
    GoogleDep,
    SessionDep,
    google_state_signer,
    telegram_link,
)
from app.api.schemas import LinkOut
from app.domain.entities import Organization
from app.domain.errors import DomainError

router = APIRouter(prefix="/integrations")

CREDENTIALS_PAGE = "/app/credentials"
Back = Literal["/app/credentials", "/app/onboarding/google"]


@router.get("/telegram/link")
def get_telegram_link(org: CurrentOrg) -> LinkOut:
    url = telegram_link("o", org.id)
    if url is None:
        raise DomainError("Telegram-бот не настроен")
    return LinkOut(url=url)


@router.get("/google/connect")
def google_connect(org: CurrentOrg, google: GoogleDep, back: Back = CREDENTIALS_PAGE) -> RedirectResponse:
    """`back`: the page the owner returns to after Google."""
    return RedirectResponse(google.authorize_url(google_state_signer.dumps({"o": org.id, "b": back})))


@router.get("/google/callback")
def google_callback(
    session: SessionDep,
    credentials: CredentialsDep,
    calendars: CalendarSyncDep,
    state: str = "",
    code: str | None = None,
) -> RedirectResponse:
    """Google redirects the browser here; `state` names the organization and the page to return to, errors go back
    to that page as `?error=`. Every master gets calendars."""
    data = google_state_signer.loads(state, max_age=600)
    org = session.get(Organization, data["o"]) if data else None
    back = data["b"] if data else CREDENTIALS_PAGE
    try:
        if org is None or code is None:
            raise DomainError("Google не выдал доступ, попробуйте подключить ещё раз")
        credentials.save(org, "google", {"code": code})
        calendars.setup(org.id)
    except DomainError as error:
        return RedirectResponse(f"{back}?error={quote(str(error))}")
    return RedirectResponse(back)
