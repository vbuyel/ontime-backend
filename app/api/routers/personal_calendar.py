from secrets import token_urlsafe
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Cookie, status
from fastapi.responses import RedirectResponse

from app.api.calendar_schemas import GoogleSettingsPatch, GoogleStatus
from app.api.deps import PlatformCalendarDep, UserCalendarDep, user_google_state_signer
from app.config import settings
from app.domain.entities import UserGoogleCredential
from app.domain.errors import DomainError

router = APIRouter(prefix="/calendar/google")
BACK = "/app/calendar"
STATE_COOKIE = "ot_calendar_oauth"
CALLBACK = "/api/calendar/google/callback"


def status_out(connection: UserGoogleCredential | None) -> GoogleStatus:
    if connection is None:
        return GoogleStatus(connected=False)
    return GoogleStatus(
        connected=True,
        email=connection.email,
        calendar_id=connection.calendar_id,
        sync_enabled=connection.sync_enabled,
        last_synced_at=connection.last_synced_at,
    )


@router.get("/status")
def google_status(platform: PlatformCalendarDep, service: UserCalendarDep) -> GoogleStatus:
    platform.require_manager()
    return status_out(service.connection(platform.user.id))


@router.get("/connect")
def google_connect(
    platform: PlatformCalendarDep, service: UserCalendarDep, back: Literal["/app/calendar"] = BACK
) -> RedirectResponse:
    platform.require_manager()
    nonce = token_urlsafe(24)
    state = user_google_state_signer.dumps(
        {"user": platform.user.id, "version": platform.user.token_version, "nonce": nonce, "back": back}
    )
    response = RedirectResponse(service.connector.authorize_url(state))
    response.set_cookie(
        STATE_COOKIE,
        nonce,
        max_age=600,
        path=CALLBACK,
        httponly=True,
        samesite="lax",
        secure=settings.public_base_url.startswith("https://"),
    )
    return response


@router.get("/callback")
def google_callback(
    platform: PlatformCalendarDep,
    service: UserCalendarDep,
    state: str = "",
    code: str | None = None,
    nonce: Annotated[str | None, Cookie(alias=STATE_COOKIE)] = None,
) -> RedirectResponse:
    platform.require_manager()
    data = user_google_state_signer.loads(state, max_age=600)
    expected = {"user": platform.user.id, "version": platform.user.token_version, "nonce": nonce, "back": BACK}
    back = BACK
    try:
        if data != expected or not nonce or not code:
            raise DomainError("Google не выдал доступ, попробуйте подключить ещё раз")
        service.connect(platform.user, code)
    except DomainError as error:
        back = f"{BACK}?error={quote(str(error))}"
    response = RedirectResponse(back)
    response.delete_cookie(STATE_COOKIE, path=CALLBACK)
    return response


@router.patch("/settings")
def google_settings(body: GoogleSettingsPatch, platform: PlatformCalendarDep, service: UserCalendarDep) -> GoogleStatus:
    platform.require_manager()
    return status_out(service.settings(platform.user, body.calendar_id, body.sync_enabled))


@router.post("/sync")
def google_sync(platform: PlatformCalendarDep, service: UserCalendarDep) -> GoogleStatus:
    platform.require_manager()
    return status_out(service.sync(platform.user))


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def google_disconnect(platform: PlatformCalendarDep, service: UserCalendarDep) -> None:
    platform.require_manager()
    service.disconnect(platform.user.id)
