from hmac import compare_digest
from typing import Annotated

from fastapi import APIRouter, Header

from app.api.deps import CalendarSyncDep, UserCalendarDep
from app.config import settings
from app.domain.errors import Unauthorized

router = APIRouter(prefix="/webhooks")


@router.post("/google")
def google(
    calendars: CalendarSyncDep,
    user_calendars: UserCalendarDep,
    x_goog_channel_id: Annotated[str, Header()],
    x_goog_resource_state: Annotated[str, Header()],
    x_goog_channel_token: Annotated[str, Header()] = "",
    x_goog_resource_id: Annotated[str, Header()] = "",
) -> None:
    """A watched calendar changed. The push has no body; `sync` only confirms a new channel."""
    if not settings.google_webhook_secret or not compare_digest(x_goog_channel_token, settings.google_webhook_secret):
        raise Unauthorized
    if x_goog_resource_state != "sync" and not user_calendars.on_push(x_goog_channel_id, x_goog_resource_id):
        calendars.on_push(x_goog_channel_id)
