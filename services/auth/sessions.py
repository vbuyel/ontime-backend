"""Sessions: sign-in, refresh-token rotation, sign-out, access-token checks."""
from __future__ import annotations

import hmac
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from core.config import settings
from services.exceptions import AuthenticationError, ValidationError
from services.logging import get_logger

from .base import AbstractSessionService
from .common import as_aware, hash_token, user_fields
from .models import CurrentUser, TokenPair, TokenRefresh, UserLogin
from .records import NewToken, RefreshTokenRecord, UserRecord
from .repository import AbstractUserRepository
from .security import (
    burn_password_check,
    create_access_token,
    create_refresh_token,
    decode_token,
    password_fingerprint,
    verify_password,
)
from .session_repository import AbstractSessionRepository

log = get_logger(__name__)

INVALID_REFRESH = "Invalid or expired refresh token"
INVALID_TOKEN = "Invalid or expired token"


class SessionService(AbstractSessionService):
    def __init__(self, users: AbstractUserRepository, sessions: AbstractSessionRepository) -> None:
        self._users = users
        self._sessions = sessions

    def login(self, data: UserLogin) -> TokenPair:
        raw_user = self._users.get_by_email(data.email)
        if not raw_user or not raw_user.is_active:
            burn_password_check(data.password)
            raise ValidationError("Invalid email or password")
        if not verify_password(data.password, raw_user.require_password()):
            raise ValidationError("Invalid email or password")
        self._users.update_last_login(raw_user.id)
        log.info("user.logged_in", user_id=str(raw_user.id))
        return self._issue_tokens(raw_user)

    def refresh(self, data: TokenRefresh) -> TokenPair:
        """Rotate a refresh token: only the used token is revoked (other devices stay
        logged in). Presenting an already-revoked token is treated as theft: every
        session of that user is revoked (reuse detection)."""
        payload = decode_token(data.refresh_token, "refresh")
        row = self._sessions.get_refresh_token(hash_token(data.refresh_token))
        if row is None or str(row.user_id) != payload["sub"]:
            raise AuthenticationError(INVALID_REFRESH)
        self._check_rotatable(row)
        raw_user = self._users.get_by_id(row.user_id, with_password=True)
        if not raw_user or not raw_user.is_active:
            raise AuthenticationError(INVALID_REFRESH)
        # Atomic compare-and-set: of two concurrent refreshes with the same token
        # only one wins; the loser is indistinguishable from a replay.
        if not self._sessions.revoke_refresh_token(row.id):
            self._sessions.revoke_user_tokens(row.user_id)
            raise AuthenticationError(INVALID_REFRESH)
        return self._issue_tokens(raw_user)

    def logout(self, refresh_token: str) -> None:
        """Revoke a single refresh token (idempotent, never reveals validity)."""
        row = self._sessions.get_refresh_token(hash_token(refresh_token))
        if row is not None and not row.revoked:
            self._sessions.revoke_refresh_token(row.id)
            log.info("user.logged_out", user_id=str(row.user_id))

    def logout_everywhere(self, user_id: str) -> None:
        self._sessions.revoke_user_tokens(uuid.UUID(user_id))
        log.info("user.logged_out_everywhere", user_id=user_id)

    def authenticate(self, access_token: str) -> CurrentUser:
        payload = decode_token(access_token, "access")
        raw_user = self._users.get_by_id(uuid.UUID(payload["sub"]), with_password=True)
        if raw_user is None or not raw_user.is_active:
            raise AuthenticationError(INVALID_TOKEN)
        if not _still_valid(payload, raw_user):
            raise AuthenticationError(INVALID_TOKEN)
        return CurrentUser(**user_fields(raw_user))

    def cleanup_expired_tokens(self) -> int:
        deleted = self._sessions.purge_expired_tokens(timedelta(days=1))
        total = sum(deleted.values())
        if total:
            log.info("auth.tokens_purged", **deleted)
        return total

    def _check_rotatable(self, row: RefreshTokenRecord) -> None:
        if row.revoked:
            self._sessions.revoke_user_tokens(row.user_id)
            log.warning("auth.refresh_token_reuse_detected", user_id=str(row.user_id))
            raise AuthenticationError(INVALID_REFRESH)
        if as_aware(row.expires_at) < datetime.now(UTC):
            raise AuthenticationError(INVALID_REFRESH)

    def _issue_tokens(self, raw_user: UserRecord) -> TokenPair:
        access_token = create_access_token(data=_access_claims(raw_user))
        refresh_token = create_refresh_token(data={"sub": str(raw_user.id)})
        expires = datetime.now(UTC) + timedelta(days=settings.refresh_token_expire_days)
        self._sessions.add_refresh_token(
            NewToken(
                id=uuid.uuid4(),
                user_id=raw_user.id,
                token_hash=hash_token(refresh_token),
                expires_at=expires,
            )
        )
        return TokenPair(
            access_token=access_token, refresh_token=refresh_token, token_type="bearer"
        )


def _access_claims(raw_user: UserRecord) -> dict[str, Any]:
    claims: dict[str, Any] = {
        "sub": str(raw_user.id),
        "role": raw_user.role,
        "pwv": password_fingerprint(raw_user.require_password()),
    }
    if raw_user.organization_id is not None:
        claims["org"] = str(raw_user.organization_id)
    return claims


def _still_valid(payload: dict[str, Any], raw_user: UserRecord) -> bool:
    """A token minted before the last logout-everywhere / password / e-mail change is
    dead, and so is one carrying the fingerprint of a password changed since."""
    cutoff = raw_user.sessions_valid_after
    issued = payload.get("iat")
    if cutoff is not None and (
        not isinstance(issued, int | float) or issued < as_aware(cutoff).timestamp()
    ):
        return False
    pwv = payload.get("pwv")
    expected = password_fingerprint(raw_user.require_password())
    return isinstance(pwv, str) and hmac.compare_digest(pwv, expected)
