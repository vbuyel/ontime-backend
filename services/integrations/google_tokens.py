"""Access tokens of stored Google grants (encrypted at rest with TOKEN_ENCRYPTION_KEY)."""
from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import TypeVar

from core.config import settings
from core.crypto import TokenCipher
from services.notifications.base import AbstractMessageQueue
from services.notifications.messages import Notice

from .google_base import AbstractGoogleTokenKeeper
from .google_repository import AbstractGoogleTokenRepository
from .ports import GoogleCalendarApi, InvalidGrant
from .records import GoogleTokenRecord

T = TypeVar("T")
REFRESH_MARGIN = timedelta(minutes=2)


def cipher() -> TokenCipher:
    """Read on each call so a rotated TOKEN_ENCRYPTION_KEY is picked up without a restart."""
    return TokenCipher(settings.token_encryption_key)


class GoogleTokenKeeper(AbstractGoogleTokenKeeper):
    def __init__(
        self,
        store: AbstractGoogleTokenRepository,
        api: GoogleCalendarApi,
        queue: AbstractMessageQueue | None = None,
    ) -> None:
        self._store = store
        self._api = api
        self._queue = queue

    def call(self, token: GoogleTokenRecord, action: Callable[[str], T]) -> T:
        try:
            try:
                return action(self._access_token(token))
            except PermissionError:
                # Expired despite the margin: force one refresh and retry once.
                return action(self._access_token(token, force=True))
        except InvalidGrant:
            self._disconnect_revoked(token)
            raise

    def _access_token(self, token: GoogleTokenRecord, force: bool = False) -> str:
        if not force and token.expires_at - datetime.now(UTC) > REFRESH_MARGIN:
            return cipher().decrypt(token.access_token_encrypted)
        fresh = self._api.refresh(cipher().decrypt(token.refresh_token_encrypted))
        self._store.update_access(
            token.id,
            cipher().encrypt(fresh.access_token),
            datetime.now(UTC) + timedelta(seconds=fresh.expires_in),
        )
        return fresh.access_token

    def _disconnect_revoked(self, token: GoogleTokenRecord) -> None:
        """``invalid_grant``: stop syncing and tell the user to reconnect."""
        self._store.revoke(token.id)
        user = self._store.get_user(token.user_id)
        if user is None or self._queue is None:
            return
        self._queue.notice(
            Notice(
                to_email=user.email,
                subject="Google Calendar disconnected",
                message="Access to your Google Calendar was revoked. Reconnect it in the settings.",
                dedupe_key=f"google-revoked:{token.id}:{token.revoked_at or 'x'}",
                organization_id=token.organization_id,
            )
        )
