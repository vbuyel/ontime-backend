"""A master's own Google Calendar as busy time for availability."""
from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from services.availability.models import CalendarUnavailable
from services.availability.ports import AbstractExternalCalendar, Interval

from .google_base import AbstractGoogleTokenKeeper
from .google_repository import AbstractGoogleTokenRepository
from .ports import GoogleApiError, GoogleCalendarApi, InvalidGrant


class GoogleBusyCalendar(AbstractExternalCalendar):
    def __init__(
        self,
        store: AbstractGoogleTokenRepository,
        api: GoogleCalendarApi,
        tokens: AbstractGoogleTokenKeeper,
    ) -> None:
        self._store = store
        self._api = api
        self._tokens = tokens

    def busy(
        self, personnel_id: str, start: datetime, end: datetime, tz: ZoneInfo
    ) -> list[Interval] | None:
        token = self._store.get_personal(uuid.UUID(personnel_id))
        if token is None:
            return None
        try:
            events = self._tokens.call(
                token, lambda access: self._api.list_events(access, start, end)
            )
        except (GoogleApiError, InvalidGrant, PermissionError) as exc:
            raise CalendarUnavailable(str(exc)) from exc
        return busy_windows(events, tz)


def busy_windows(events: list[dict[str, Any]], tz: ZoneInfo) -> list[Interval]:
    """Opaque, non-cancelled events as UTC intervals. Titles are discarded."""
    windows: list[Interval] = []
    for event in events:
        if event.get("status") == "cancelled" or event.get("transparency") == "transparent":
            continue
        start = _google_bound(event.get("start") or {}, tz)
        end = _google_bound(event.get("end") or {}, tz)
        if start is not None and end is not None and end > start:
            windows.append((start, end))
    return windows


def _google_bound(value: dict[str, Any], tz: ZoneInfo) -> datetime | None:
    if stamp := value.get("dateTime"):
        parsed = datetime.fromisoformat(stamp)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=tz)
        return parsed.astimezone(UTC)
    if day := value.get("date"):
        return datetime.combine(date.fromisoformat(day), time.min, tz).astimezone(UTC)
    return None
