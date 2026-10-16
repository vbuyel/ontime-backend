"""Google Calendar connection (OAuth2, API process).

* ``calendar.events`` scope only; a CSRF-safe ``state`` bound to the user;
* tokens are stored encrypted (``TOKEN_ENCRYPTION_KEY``, see ``google_tokens``);
* syncing runs from the outbox relay (``google_sync``) — never inside an API request.
"""
from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from core.config import settings
from services.exceptions import ConflictError, PermissionDeniedError, ValidationError

from .google_base import AbstractGoogleCalendarService
from .google_repository import AbstractGoogleTokenRepository
from .google_tokens import cipher
from .ports import GoogleCalendarApi, InvalidGrant, TokenSet
from .records import GoogleUserRecord

SCOPE = "https://www.googleapis.com/auth/calendar.events"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
STATE_TTL = timedelta(minutes=10)


class GoogleCalendarService(AbstractGoogleCalendarService):
    def __init__(self, store: AbstractGoogleTokenRepository, api: GoogleCalendarApi) -> None:
        self._store = store
        self._api = api

    # ------------------------------------------------------------------
    # OAuth (API process)
    # ------------------------------------------------------------------
    def _is_configured(self) -> bool:
        return bool(
            settings.google_client_id
            and settings.google_client_secret
            and cipher().configured
        )

    def connect_url(self, user_id: str, role: str) -> str:
        if role not in ("admin", "staff"):
            raise PermissionDeniedError("Insufficient permissions")
        if not self._is_configured():
            raise ConflictError("Google Calendar is not configured")
        state = secrets.token_urlsafe(32)
        self._store.create_state(state, uuid.UUID(user_id), datetime.now(UTC) + STATE_TTL)
        return f"{AUTH_URL}?{urlencode(_auth_query(state))}"

    def complete(self, code: str, state: str) -> None:
        """Callback (a browser redirect: no Authorization header). The one-time, short-lived
        ``state`` is what ties the grant to the user who started the flow (CSRF protection)."""
        owner = self._store.consume_state(state)
        if owner is None:
            raise ValidationError("Invalid or expired OAuth state")
        user = self._store.get_user(owner)
        if user is None or user.organization_id is None:
            raise PermissionDeniedError("Insufficient permissions")
        try:
            tokens = self._api.exchange_code(code)
        except InvalidGrant:
            raise ValidationError("The authorization code is invalid or expired") from None
        if not tokens.refresh_token:
            raise ValidationError("Google did not return a refresh token; reconnect with consent")
        self._store.upsert_token(**_grant_fields(user, tokens))

    def status(self, user_id: str) -> dict[str, Any]:
        token = self._store.get_by_user(uuid.UUID(user_id))
        connected = token is not None and token.revoked_at is None
        return {
            "configured": self._is_configured(),
            "connected": connected,
            "scope": "business" if token and token.personnel_id is None else "personal",
        }

    def disconnect(self, user_id: str) -> None:
        self._store.delete_by_user(uuid.UUID(user_id))


def _auth_query(state: str) -> dict[str, str]:
    return {
        "client_id": settings.google_client_id,
        "redirect_uri": settings.google_redirect_uri,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",  # always return a refresh token
        "include_granted_scopes": "true",
        "state": state,
    }


def _grant_fields(user: GoogleUserRecord, tokens: TokenSet) -> dict[str, Any]:
    assert tokens.refresh_token is not None and user.organization_id is not None
    return {
        "user_id": user.id,
        "organization_id": user.organization_id,
        # admin -> the business calendar (all masters); staff -> only their own master.
        "personnel_id": user.personnel_id if user.role == "staff" else None,
        "access_token_encrypted": cipher().encrypt(tokens.access_token),
        "refresh_token_encrypted": cipher().encrypt(tokens.refresh_token),
        "expires_at": datetime.now(UTC) + timedelta(seconds=tokens.expires_in),
        "scopes": tokens.scope or SCOPE,
    }
