"""Google Calendar integration.

* OAuth2 (``calendar.events`` scope only), CSRF-safe ``state`` bound to the user;
* tokens are stored encrypted (``TOKEN_ENCRYPTION_KEY``);
* sync runs from the outbox relay (worker) — never inside an API request;
* event ids are derived from ``(booking, calendar)``, so redelivery is idempotent:
  insert answering 409 becomes a patch, delete answering 404/410 is success.

A.12: the admin's calendar shows the bookings of every master; a master's calendar only
their own.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import httpx

from core.config import settings
from core.crypto import TokenCipher
from services.exceptions import ConflictError, DomainError, PermissionDeniedError, ValidationError
from services.logging import get_logger
from services.shared.events import DomainEvent

if TYPE_CHECKING:
    from database.repositories.google import SqlGoogleTokenRepository
    from services.bookings.service import BookingService
    from services.catalog.service import CatalogService
    from services.customers.service import CustomerService
    from services.notifications.service import NotificationService
    from services.personnel.service import PersonnelService

log = get_logger(__name__)

SCOPE = "https://www.googleapis.com/auth/calendar.events"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
STATE_TTL = timedelta(minutes=10)
REFRESH_MARGIN = timedelta(minutes=2)


class InvalidGrant(Exception):
    """The refresh token was revoked / expired: the user must reconnect."""


class GoogleApiError(Exception):
    """A transient or unexpected Google failure (the outbox retries it)."""


@dataclass(frozen=True)
class TokenSet:
    access_token: str
    refresh_token: str | None
    expires_in: int
    scope: str = ""


class GoogleCalendarApi(Protocol):
    def exchange_code(self, code: str) -> TokenSet: ...
    def refresh(self, refresh_token: str) -> TokenSet: ...
    def insert_event(self, access_token: str, body: dict[str, Any]) -> bool:
        """``True`` created, ``False`` already exists."""
        ...
    def patch_event(self, access_token: str, event_id: str, body: dict[str, Any]) -> bool:
        """``False`` when the event does not exist."""
        ...
    def delete_event(self, access_token: str, event_id: str) -> None: ...
    def list_events(
        self, access_token: str, time_min: datetime, time_max: datetime
    ) -> list[dict[str, Any]]:
        """Events overlapping ``[time_min, time_max)``. Titles stay inside this process."""
        ...


class HttpGoogleCalendarApi:
    def __init__(self, timeout: float = 10.0) -> None:
        self._http = httpx.Client(timeout=timeout)

    def _token_request(self, data: dict[str, str]) -> TokenSet:
        resp = self._http.post(TOKEN_URL, data=data)
        if resp.status_code == 400 and resp.json().get("error") == "invalid_grant":
            raise InvalidGrant()
        if resp.status_code != 200:
            raise GoogleApiError(f"token endpoint answered {resp.status_code}")
        body = resp.json()
        return TokenSet(
            access_token=body["access_token"],
            refresh_token=body.get("refresh_token"),
            expires_in=int(body.get("expires_in", 3600)),
            scope=body.get("scope", ""),
        )

    def exchange_code(self, code: str) -> TokenSet:
        return self._token_request(
            {
                "code": code,
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "redirect_uri": settings.google_redirect_uri,
                "grant_type": "authorization_code",
            }
        )

    def refresh(self, refresh_token: str) -> TokenSet:
        return self._token_request(
            {
                "refresh_token": refresh_token,
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "grant_type": "refresh_token",
            }
        )

    @staticmethod
    def _auth(token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def insert_event(self, access_token: str, body: dict[str, Any]) -> bool:
        resp = self._http.post(EVENTS_URL, json=body, headers=self._auth(access_token))
        if resp.status_code == 409:
            return False
        if resp.status_code == 401:
            raise PermissionError("access token rejected")
        if resp.status_code >= 300:
            raise GoogleApiError(f"insert answered {resp.status_code}")
        return True

    def patch_event(self, access_token: str, event_id: str, body: dict[str, Any]) -> bool:
        resp = self._http.patch(
            f"{EVENTS_URL}/{event_id}", json=body, headers=self._auth(access_token)
        )
        if resp.status_code in (404, 410):
            return False
        if resp.status_code == 401:
            raise PermissionError("access token rejected")
        if resp.status_code >= 300:
            raise GoogleApiError(f"patch answered {resp.status_code}")
        return True

    def delete_event(self, access_token: str, event_id: str) -> None:
        resp = self._http.delete(f"{EVENTS_URL}/{event_id}", headers=self._auth(access_token))
        if resp.status_code in (404, 410):
            return
        if resp.status_code == 401:
            raise PermissionError("access token rejected")
        if resp.status_code >= 300:
            raise GoogleApiError(f"delete answered {resp.status_code}")

    def list_events(
        self, access_token: str, time_min: datetime, time_max: datetime
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page: str | None = None
        for _ in range(10):
            params: dict[str, str] = {
                "timeMin": time_min.astimezone(UTC).isoformat(),
                "timeMax": time_max.astimezone(UTC).isoformat(),
                "singleEvents": "true",
                "orderBy": "startTime",
                "maxResults": "250",
                "showDeleted": "false",
            }
            if page:
                params["pageToken"] = page
            try:
                resp = self._http.get(EVENTS_URL, params=params, headers=self._auth(access_token))
            except httpx.HTTPError as exc:
                raise GoogleApiError("calendar request failed") from exc
            if resp.status_code == 401:
                raise PermissionError("access token rejected")
            if resp.status_code >= 300:
                raise GoogleApiError(f"list answered {resp.status_code}")
            body = resp.json()
            items.extend(body.get("items") or [])
            page = body.get("nextPageToken")
            if not page:
                break
        return items


def _busy_windows(events: list[dict[str, Any]], tz: ZoneInfo) -> list[tuple[datetime, datetime]]:
    """Opaque, non-cancelled events as UTC intervals. Titles are discarded."""
    windows: list[tuple[datetime, datetime]] = []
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


def event_id_for(booking_id: str, token_id: uuid.UUID) -> str:
    """Deterministic Google event id (base32hex alphabet ``a-v0-9``, 5..1024 chars)."""
    digest = hashlib.sha1(f"{booking_id}:{token_id}".encode()).digest()
    return base64.b32hexencode(digest).decode().lower().rstrip("=")


class GoogleCalendarService:
    def __init__(
        self,
        store: SqlGoogleTokenRepository,
        api: GoogleCalendarApi,
        bookings: BookingService,
        catalog: CatalogService,
        customers: CustomerService,
        personnel: PersonnelService,
        notifications: NotificationService | None = None,
    ) -> None:
        self._store = store
        self._api = api
        self._bookings = bookings
        self._catalog = catalog
        self._customers = customers
        self._personnel = personnel
        self._notifications = notifications

    @property
    def _cipher(self) -> TokenCipher:
        # Read on each call so a rotated TOKEN_ENCRYPTION_KEY is picked up without a restart.
        return TokenCipher(settings.token_encryption_key)

    # ------------------------------------------------------------------
    # OAuth (API process)
    # ------------------------------------------------------------------
    def _is_configured(self) -> bool:
        return bool(
            settings.google_client_id
            and settings.google_client_secret
            and self._cipher.configured
        )

    def connect_url(self, user_id: str, role: str) -> str:
        if role not in ("admin", "staff"):
            raise PermissionDeniedError("Insufficient permissions")
        if not self._is_configured():
            raise ConflictError("Google Calendar is not configured")
        state = secrets.token_urlsafe(32)
        self._store.create_state(state, uuid.UUID(user_id), datetime.now(UTC) + STATE_TTL)
        query = urlencode(
            {
                "client_id": settings.google_client_id,
                "redirect_uri": settings.google_redirect_uri,
                "response_type": "code",
                "scope": SCOPE,
                "access_type": "offline",
                "prompt": "consent",  # always return a refresh token
                "include_granted_scopes": "true",
                "state": state,
            }
        )
        return f"{AUTH_URL}?{query}"

    def complete(self, code: str, state: str) -> None:
        """Callback (a browser redirect: no Authorization header). The one-time, short-lived
        ``state`` is what ties the grant to the user who started the flow (CSRF protection)."""
        owner = self._store.consume_state(state)
        if owner is None:
            raise ValidationError("Invalid or expired OAuth state")
        user = self._store.get_user(owner)
        if user is None or user["organization_id"] is None:
            raise PermissionDeniedError("Insufficient permissions")
        try:
            tokens = self._api.exchange_code(code)
        except InvalidGrant:
            raise ValidationError("The authorization code is invalid or expired") from None
        if not tokens.refresh_token:
            raise ValidationError("Google did not return a refresh token; reconnect with consent")
        self._store.upsert_token(
            user_id=owner,
            organization_id=user["organization_id"],
            # admin -> the business calendar (all masters); staff -> only their own master.
            personnel_id=user["personnel_id"] if user["role"] == "staff" else None,
            access_token_encrypted=self._cipher.encrypt(tokens.access_token),
            refresh_token_encrypted=self._cipher.encrypt(tokens.refresh_token),
            expires_at=datetime.now(UTC) + timedelta(seconds=tokens.expires_in),
            scopes=tokens.scope or SCOPE,
        )

    def status(self, user_id: str) -> dict[str, Any]:
        token = self._store.get_by_user(uuid.UUID(user_id))
        connected = token is not None and token["revoked_at"] is None
        return {
            "configured": self._is_configured(),
            "connected": connected,
            "scope": "business" if token and token["personnel_id"] is None else "personal",
        }

    def disconnect(self, user_id: str) -> None:
        self._store.delete_by_user(uuid.UUID(user_id))

    def external_busy(
        self, personnel_id: str, start: datetime, end: datetime, tz: ZoneInfo
    ) -> list[tuple[datetime, datetime]] | None:
        """Busy windows on this master's own calendar.

        ``None`` when that master has not connected a calendar. Raises when the
        calendar is connected but Google cannot be read.
        """
        token = self._store.get_personal(uuid.UUID(personnel_id))
        if token is None:
            return None
        try:
            access = self._access_token(token)
            try:
                raw = self._api.list_events(access, start, end)
            except PermissionError:
                access = self._access_token(token, force=True)
                raw = self._api.list_events(access, start, end)
        except InvalidGrant:
            self._disconnect_revoked(token)
            raise
        return _busy_windows(raw, tz)

    # ------------------------------------------------------------------
    # Event handler (worker)
    # ------------------------------------------------------------------
    def handle(self, event: DomainEvent) -> None:
        if event.name not in (
            "booking.confirmed",
            "booking.rescheduled",
            "booking.cancelled",
            "booking.expired",
        ):
            return
        booking = self._bookings.get(event.data["booking_id"])
        tokens = self._store.list_for_booking(
            uuid.UUID(booking.organization_id), uuid.UUID(booking.personnel_id)
        )
        for token in tokens:
            self._sync(token, booking, event.name)

    def _sync(self, token: dict, booking: Any, event_name: str) -> None:
        event_id = event_id_for(booking.id, token["id"])
        try:
            access = self._access_token(token)
            try:
                self._apply(access, event_id, booking, event_name)
            except PermissionError:
                # Expired despite the margin: force one refresh and retry once.
                access = self._access_token(token, force=True)
                self._apply(access, event_id, booking, event_name)
        except InvalidGrant:
            self._disconnect_revoked(token)

    def _apply(self, access: str, event_id: str, booking: Any, event_name: str) -> None:
        if event_name in ("booking.cancelled", "booking.expired"):
            self._api.delete_event(access, event_id)
            return
        if booking.status.value != "confirmed":
            return  # e.g. a stale "confirmed" event for a booking that was cancelled since
        body = self._event_body(booking)
        if event_name == "booking.rescheduled":
            if not self._api.patch_event(access, event_id, body):
                self._api.insert_event(access, {"id": event_id, **body})
            return
        if not self._api.insert_event(access, {"id": event_id, **body}):
            self._api.patch_event(access, event_id, body)

    def _access_token(self, token: dict, force: bool = False) -> str:
        if not force and token["expires_at"] - datetime.now(UTC) > REFRESH_MARGIN:
            return self._cipher.decrypt(token["access_token_encrypted"])
        fresh = self._api.refresh(self._cipher.decrypt(token["refresh_token_encrypted"]))
        self._store.update_access(
            token["id"],
            self._cipher.encrypt(fresh.access_token),
            datetime.now(UTC) + timedelta(seconds=fresh.expires_in),
        )
        return fresh.access_token

    def _disconnect_revoked(self, token: dict) -> None:
        """``invalid_grant``: stop syncing and tell the user to reconnect."""
        self._store.revoke(token["id"])
        user = self._store.get_user(token["user_id"])
        if user and self._notifications is not None:
            self._notifications.queue_notice(
                to_email=user["email"],
                subject="Google Calendar disconnected",
                message="Access to your Google Calendar was revoked. Reconnect it in the settings.",
                dedupe_key=f"google-revoked:{token['id']}:{token['revoked_at'] or 'x'}",
                organization_id=token["organization_id"],
            )

    def _event_body(self, booking: Any) -> dict[str, Any]:
        try:
            service = self._catalog.get(booking.service_id, include_deleted=True).name
            master = self._personnel.get(booking.personnel_id, include_deleted=True).name
            customer = self._customers.get(booking.customer_id)
            who = f"{customer.first_name} {customer.last_name}".strip()
        except DomainError:
            service, master, who = "Booking", "", ""
        return {
            "summary": f"{service} — {who}".strip(" —"),
            "description": f"Master: {master}\nOnTime booking {booking.id}",
            "start": {"dateTime": booking.start.astimezone(UTC).isoformat(), "timeZone": "UTC"},
            "end": {"dateTime": booking.end.astimezone(UTC).isoformat(), "timeZone": "UTC"},
        }
