import uuid
from datetime import datetime, time, timedelta
from typing import Any
from urllib.parse import urlencode

from app.domain.clock import MINSK
from app.domain.ports import CalendarEvent, CalendarSync, OAuthConnector, PersonalCalendar, Span

HOURS = (time(10), time(20))  # every master works these hours every day
HOURS_PREFIX = "dev-hours-"


class DevGoogleConnector(OAuthConnector):
    """DEVELOPMENT_MODE: «Подключить Google» goes straight back to the callback, no Google account needed."""

    def __init__(self, redirect_uri: str) -> None:
        self.redirect_uri = redirect_uri

    def authorize_url(self, state: str) -> str:
        return f"{self.redirect_uri}?{urlencode({'state': state, 'code': uuid.uuid4().hex})}"

    def connect(self, form: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        return f"{form['code']}@dev.local", {"refresh_token": form["code"]}

    def test(self, secret: dict[str, Any]) -> None:
        pass


class DevCalendar(CalendarSync, PersonalCalendar):
    """DEVELOPMENT_MODE: events live in memory until the backend restarts; working-hours calendars are always
    HOURS, and no one edits the calendars from outside."""

    def __init__(self) -> None:
        self.events: dict[str, dict[str, CalendarEvent]] = {}

    def create_calendar(self, token: str, title: str) -> str:
        prefix = HOURS_PREFIX if title.endswith("рабочие часы") else "dev-records-"
        return f"{prefix}{uuid.uuid4().hex}"

    def share(self, token: str, calendar_id: str, email: str) -> None:
        pass

    def put(self, token: str, calendar_id: str, event_id: str, event: CalendarEvent) -> None:
        self.events.setdefault(calendar_id, {})[event_id] = event

    def delete(self, token: str, calendar_id: str, event_id: str) -> None:
        self.events.get(calendar_id, {}).pop(event_id, None)

    def busy(self, token: str, calendar_ids: list[str], start: datetime, end: datetime) -> dict[str, list[Span]]:
        return {
            calendar_id: self._hours(start, end)
            if calendar_id.startswith(HOURS_PREFIX)
            else self._taken(calendar_id, start, end)
            for calendar_id in calendar_ids
        }

    def events_between(self, token: str, calendar_id: str, start: datetime, end: datetime) -> dict[str, CalendarEvent]:
        return {
            event_id: event
            for event_id, event in self.events.get(calendar_id, {}).items()
            if event.starts_at < end and event.ends_at > start
        }

    def personal_changes(
        self, token: str, calendar_id: str, sync_token: str | None
    ) -> tuple[dict[str, CalendarEvent | None], str, bool]:
        return dict(self.events.get(f"{token}:{calendar_id}", {})), "dev", True

    def personal_watch(self, token: str, calendar_id: str, channel_id: str) -> tuple[str, datetime]:
        return channel_id, self.watch(token, calendar_id, channel_id)

    def stop_watch(self, token: str, channel_id: str, resource_id: str) -> None:
        pass

    def changes(
        self, token: str, calendar_id: str, sync_token: str | None
    ) -> tuple[dict[str, CalendarEvent | None], str]:
        return {}, "dev"

    def watch(self, token: str, calendar_id: str, channel_id: str) -> datetime:
        return datetime.now(MINSK) + timedelta(days=365)

    def _taken(self, calendar_id: str, start: datetime, end: datetime) -> list[Span]:
        events = self.events.get(calendar_id, {}).values()
        return sorted((e.starts_at, e.ends_at) for e in events if e.starts_at < end and e.ends_at > start)

    @staticmethod
    def _hours(start: datetime, end: datetime) -> list[Span]:
        day, spans = start.astimezone(MINSK).date(), []
        while (opens := datetime.combine(day, HOURS[0], MINSK)) < end:
            closes = datetime.combine(day, HOURS[1], MINSK)
            if closes > start:
                spans.append((max(opens, start), min(closes, end)))
            day += timedelta(days=1)
        return spans


class DevPersonalCalendar(DevCalendar):
    def put(self, token: str, calendar_id: str, event_id: str, event: CalendarEvent) -> None:
        super().put(token, f"{token}:{calendar_id}", event_id, event)

    def delete(self, token: str, calendar_id: str, event_id: str) -> None:
        super().delete(token, f"{token}:{calendar_id}", event_id)
