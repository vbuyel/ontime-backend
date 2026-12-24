# Google OAuth 2.0 web-server flow (https://developers.google.com/identity/protocols/oauth2/web-server):
#   GET https://accounts.google.com/o/oauth2/v2/auth?client_id&redirect_uri&response_type=code&scope&state
#       &access_type=offline&prompt=consent  (refresh_token is only returned with offline access; consent forces it
#       on every connect, not only the first one)
#   POST https://oauth2.googleapis.com/token (form) grant_type=authorization_code: code, client_id, client_secret,
#       redirect_uri → {access_token, expires_in, refresh_token, id_token, ...}; grant_type=refresh_token:
#       refresh_token, client_id, client_secret → {access_token, ...}
# Scopes: calendar.app.created (create secondary calendars, list, watch and change events on them only;
# calendar.events cannot create calendars), calendar.acls (acl.insert accepts only it or the full `calendar` scope),
# calendar.freebusy (freeBusy.query does not accept calendar.app.created) and `openid email`, so the id_token names
# the account. calendar.acls is a sensitive scope: until Google verifies the
# app, it shows the «unverified app» screen and is limited to 100 new users. An id_token received directly from the
# token endpoint over HTTPS needs no signature check (https://developers.google.com/identity/openid-connect/openid-connect).
#
# Calendar API v3 (https://developers.google.com/workspace/calendar/api/v3/reference, checked 2026-10-20):
#   POST calendars {summary, timeZone} → {id}; POST calendars/{id}/acl {role: writer, scope: {type: user, value}}
#   POST/PUT/DELETE calendars/{id}/events[/{eventId}]: PUT replaces the whole event; a deleted one answers 404 or 410.
#       POST may set `id` (5–1024 chars of a-v and 0-9, unique per calendar); an unknown id on PUT answers 404.
#   POST freeBusy {timeMin, timeMax, items: [{id}]} (at most 50 calendars) → {calendars: {id: {busy: [{start, end}],
#       errors?}}}: opaque events only, overlapping ones merged.
#   GET calendars/{id}/events: `syncToken` cannot be combined with timeMin/timeMax/q/orderBy/privateExtendedProperty,
#       so the full sync alone takes timeMin; incremental results always include
#       deleted events ({id, status: cancelled}); `nextSyncToken` is on the last page only; 410 = token expired,
#       sync again from scratch. singleEvents=true expands recurring events into instances.
#   POST calendars/{id}/events/watch {id, type: web_hook, address (HTTPS, valid certificate), token} → {resourceId,
#       expiration (unix ms)}; default ttl 7 days, no renewal: watch again under a new id, old channels just expire.
#       Pushes have no body; headers X-Goog-Channel-ID, X-Goog-Channel-Token, X-Goog-Resource-State (sync on
#       creation, then exists / not_exists). Pushes may be missed, so calendars are also polled.
import threading
from datetime import UTC, date, datetime, time
from typing import Any
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

import httpx
import jwt
from cachetools import TTLCache

from app.domain.clock import MINSK
from app.domain.errors import CalendarUnavailable, InvalidCredential
from app.domain.ports import CalendarEvent, CalendarSync, OAuthConnector, PersonalCalendar, Span

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API_URL = "https://www.googleapis.com/calendar/v3"
SCOPE = " ".join(
    ["openid", "email"]
    + [f"https://www.googleapis.com/auth/calendar.{scope}" for scope in ("app.created", "acls", "freebusy")]
)
REVOKED = "Google не подтвердил доступ, подключите Google Календарь заново"


class GoogleConnector(OAuthConnector):
    def __init__(self, client_id: str, client_secret: str, redirect_uri: str, scope: str = SCOPE) -> None:
        self.client = {"client_id": client_id, "client_secret": client_secret}
        self.redirect_uri = redirect_uri
        self.scope = scope

    def authorize_url(self, state: str) -> str:
        params = {
            "client_id": self.client["client_id"],
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": self.scope,
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
        return f"{AUTH_URL}?{urlencode(params)}"

    def connect(self, form: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        tokens = self._token(
            {"grant_type": "authorization_code", "code": form["code"], "redirect_uri": self.redirect_uri}
        )
        try:
            email = jwt.decode(tokens["id_token"], options={"verify_signature": False})["email"]
            return email, {"refresh_token": tokens["refresh_token"]}
        except (KeyError, jwt.InvalidTokenError) as error:
            raise InvalidCredential(REVOKED) from error

    def test(self, secret: dict[str, Any]) -> None:
        self.access_token(secret["refresh_token"])

    def access_token(self, refresh_token: str) -> str:
        return self._token({"grant_type": "refresh_token", "refresh_token": refresh_token})["access_token"]

    def _token(self, form: dict[str, str]) -> dict[str, Any]:
        try:
            response = httpx.post(TOKEN_URL, data=self.client | form, timeout=5)
        except httpx.HTTPError as error:
            raise CalendarUnavailable from error
        if response.status_code in (400, 401):  # invalid_grant: access revoked or the code expired
            raise InvalidCredential(REVOKED)
        if not response.is_success:
            raise CalendarUnavailable
        return response.json()


def moment(value: dict[str, str], zone: ZoneInfo = MINSK) -> datetime:
    """An event's `start`/`end`: `dateTime`, or `date` for all-day events (midnight in Minsk)."""
    if "dateTime" in value:
        timestamp = datetime.fromisoformat(value["dateTime"])
        return (
            timestamp
            if timestamp.tzinfo
            else timestamp.replace(tzinfo=ZoneInfo(value["timeZone"]) if "timeZone" in value else zone)
        )
    return datetime.combine(date.fromisoformat(value["date"]), time(), zone)


def parse_event(item: dict[str, Any], zone: ZoneInfo = MINSK) -> CalendarEvent | None:
    if item.get("status") == "cancelled" or item.get("transparency") == "transparent":
        return None
    return CalendarEvent(item.get("summary", ""), moment(item["start"], zone), moment(item["end"], zone))


class GoogleCalendar(CalendarSync, PersonalCalendar):
    """Access tokens are cached for 50 minutes (Google issues them for an hour)."""

    def __init__(
        self,
        connector: GoogleConnector,
        webhook_url: str,
        channel_token: str,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.connector = connector
        self.webhook_url = webhook_url
        self.channel_token = channel_token
        self.http = httpx.Client(base_url=API_URL, transport=transport, timeout=10)
        self.access: TTLCache[str, str] = TTLCache(maxsize=1024, ttl=3000)
        self._access_lock = threading.Lock()

    def create_calendar(self, token: str, title: str) -> str:
        return self._call(token, "POST", "/calendars", json={"summary": title, "timeZone": "Europe/Minsk"})["id"]

    def share(self, token: str, calendar_id: str, email: str) -> None:
        rule = {"role": "writer", "scope": {"type": "user", "value": email}}
        self._call(token, "POST", f"/calendars/{quote(calendar_id, safe='')}/acl", json=rule)

    def put(self, token: str, calendar_id: str, event_id: str, event: CalendarEvent) -> None:
        path = f"/calendars/{quote(calendar_id, safe='')}/events"
        body = {
            "summary": event.title,
            "description": event.description,
            "start": {"dateTime": event.starts_at.isoformat()},
            "end": {"dateTime": event.ends_at.isoformat()},
        }
        if self._call(token, "PUT", f"{path}/{event_id}", gone=True, json=body) is None:
            self._call(token, "POST", path, json=body | {"id": event_id})

    def delete(self, token: str, calendar_id: str, event_id: str) -> None:
        self._call(token, "DELETE", f"/calendars/{quote(calendar_id, safe='')}/events/{event_id}", gone=True)

    def busy(self, token: str, calendar_ids: list[str], start: datetime, end: datetime) -> dict[str, list[Span]]:
        if not calendar_ids:
            return {}
        query = {"timeMin": start.isoformat(), "timeMax": end.isoformat(), "items": [{"id": i} for i in calendar_ids]}
        response = self._call(token, "POST", "/freeBusy", json=query)
        try:
            calendars = response["calendars"]
            result = {}
            for key in calendar_ids:
                entry = calendars[key]
                if not isinstance(entry, dict) or entry.get("errors") or not isinstance(entry["busy"], list):
                    raise CalendarUnavailable
                result[key] = [
                    (datetime.fromisoformat(b["start"]), datetime.fromisoformat(b["end"])) for b in entry["busy"]
                ]
            return result
        except (KeyError, TypeError, ValueError) as error:
            raise CalendarUnavailable from error

    def events_between(self, token: str, calendar_id: str, start: datetime, end: datetime) -> dict[str, CalendarEvent]:
        events, _ = self._list(token, calendar_id, {"timeMin": start.isoformat(), "timeMax": end.isoformat()})
        return {key: event for key, event in events.items() if event is not None}

    def changes(
        self, token: str, calendar_id: str, sync_token: str | None
    ) -> tuple[dict[str, CalendarEvent | None], str]:
        changes, next_token, _ = self.personal_changes(token, calendar_id, sync_token)
        return changes, next_token

    def personal_changes(
        self, token: str, calendar_id: str, sync_token: str | None
    ) -> tuple[dict[str, CalendarEvent | None], str, bool]:
        query = {"syncToken": sync_token} if sync_token else {"timeMin": datetime.now(UTC).isoformat()}
        try:
            changes, next_token = self._list(token, calendar_id, query)
        except ExpiredSyncToken:
            return self.personal_changes(token, calendar_id, None)
        return changes, next_token, sync_token is None

    def _list(
        self, token: str, calendar_id: str, params: dict[str, str]
    ) -> tuple[dict[str, CalendarEvent | None], str]:
        path = f"/calendars/{quote(calendar_id, safe='')}/events"
        query = {"singleEvents": "true", "showDeleted": "true", "maxResults": "2500"} | params
        changed: dict[str, CalendarEvent | None] = {}
        while True:
            data = self._call(token, "GET", path, expired_sync="syncToken" in query, params=query)
            zone = ZoneInfo(data.get("timeZone") or MINSK.key)
            for item in data.get("items", []):
                changed[item["id"]] = parse_event(item, zone)
            if "nextPageToken" not in data:
                return changed, data.get("nextSyncToken", "")
            query["pageToken"] = data["nextPageToken"]

    def watch(self, token: str, calendar_id: str, channel_id: str) -> datetime:
        return self.personal_watch(token, calendar_id, channel_id)[1]

    def personal_watch(self, token: str, calendar_id: str, channel_id: str) -> tuple[str, datetime]:
        channel = {"id": channel_id, "type": "web_hook", "address": self.webhook_url, "token": self.channel_token}
        data = self._call(token, "POST", f"/calendars/{quote(calendar_id, safe='')}/events/watch", json=channel)
        return data["resourceId"], datetime.fromtimestamp(int(data["expiration"]) / 1000, UTC)

    def stop_watch(self, token: str, channel_id: str, resource_id: str) -> None:
        self._call(token, "POST", "/channels/stop", gone=True, json={"id": channel_id, "resourceId": resource_id})

    def _call(
        self, token: str, method: str, path: str, gone: bool = False, expired_sync: bool = False, **kwargs: Any
    ) -> Any:
        """The response body; None for 404/410 when `gone` is expected."""
        with self._access_lock:
            access_token = self.access.get(token)
        if access_token is None:
            access_token = self.connector.access_token(token)
            with self._access_lock:
                self.access[token] = access_token
        try:
            response = self.http.request(method, path, headers={"Authorization": f"Bearer {access_token}"}, **kwargs)
        except httpx.HTTPError as error:
            raise CalendarUnavailable from error
        if expired_sync and response.status_code == 410:
            raise ExpiredSyncToken
        if gone and response.status_code in (404, 410):
            return None
        if response.status_code == 401:
            with self._access_lock:
                self.access.pop(token, None)
            raise InvalidCredential(REVOKED)
        if not response.is_success:
            raise CalendarUnavailable
        return response.json() if response.content else None


class ExpiredSyncToken(Exception):
    pass
