"""``httpx`` adapter of the Google Calendar API (OAuth token endpoint + events)."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx

from core.config import settings

from .ports import GoogleApiError, GoogleCalendarApi, InvalidGrant, TokenSet

TOKEN_URL = "https://oauth2.googleapis.com/token"
EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
MAX_PAGES = 10


def _check(resp: httpx.Response, action: str, missing_ok: tuple[int, ...] = ()) -> bool:
    """``False`` for an accepted "missing" status; raises on any other failure."""
    if resp.status_code in missing_ok:
        return False
    if resp.status_code == 401:
        raise PermissionError("access token rejected")
    if resp.status_code >= 300:
        raise GoogleApiError(f"{action} answered {resp.status_code}")
    return True


class HttpGoogleCalendarApi(GoogleCalendarApi):
    def __init__(self, timeout: float = 10.0) -> None:
        self._http = httpx.Client(timeout=timeout)

    # --- OAuth tokens ---------------------------------------------------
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

    # --- events ---------------------------------------------------------
    def insert_event(
        self, access_token: str, body: dict[str, Any], notify: bool = False
    ) -> bool:
        resp = self._http.post(
            EVENTS_URL, json=body, params=_updates(notify), headers=_auth(access_token)
        )
        return _check(resp, "insert", missing_ok=(409,))

    def patch_event(
        self, access_token: str, event_id: str, body: dict[str, Any], notify: bool = False
    ) -> bool:
        url = f"{EVENTS_URL}/{event_id}"
        resp = self._http.patch(url, json=body, params=_updates(notify), headers=_auth(access_token))
        return _check(resp, "patch", missing_ok=(404, 410))

    def delete_event(self, access_token: str, event_id: str, notify: bool = False) -> None:
        resp = self._http.delete(
            f"{EVENTS_URL}/{event_id}", params=_updates(notify), headers=_auth(access_token)
        )
        _check(resp, "delete", missing_ok=(404, 410))

    def list_events(
        self, access_token: str, time_min: datetime, time_max: datetime
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page: str | None = None
        for _ in range(MAX_PAGES):
            body = self._events_page(access_token, _list_params(time_min, time_max, page))
            items.extend(body.get("items") or [])
            page = body.get("nextPageToken")
            if not page:
                break
        return items

    def _events_page(self, access_token: str, params: dict[str, str]) -> dict[str, Any]:
        try:
            resp = self._http.get(EVENTS_URL, params=params, headers=_auth(access_token))
        except httpx.HTTPError as exc:
            raise GoogleApiError("calendar request failed") from exc
        _check(resp, "list")
        body: dict[str, Any] = resp.json()
        return body


def _updates(notify: bool) -> dict[str, str]:
    """Google tells the guests (invitation, new time, cancellation) only when asked to."""
    return {"sendUpdates": "all" if notify else "none"}


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _list_params(time_min: datetime, time_max: datetime, page: str | None) -> dict[str, str]:
    params = {
        "timeMin": time_min.astimezone(UTC).isoformat(),
        "timeMax": time_max.astimezone(UTC).isoformat(),
        "singleEvents": "true",
        "orderBy": "startTime",
        "maxResults": "250",
        "showDeleted": "false",
    }
    if page:
        params["pageToken"] = page
    return params
