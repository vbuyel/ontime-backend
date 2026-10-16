"""Forgotten password: a one-hour, single-use link."""
from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta

from services.exceptions import ValidationError
from services.logging import get_logger

from .base import AbstractPasswordResetService
from .common import as_aware, hash_token
from .models import PasswordReset, PasswordResetRequest
from .records import NewToken
from .repository import AbstractUserRepository
from .reset_repository import AbstractResetTokenRepository
from .security import hash_password
from .session_repository import AbstractSessionRepository

log = get_logger(__name__)

RESET_TTL = timedelta(hours=1)
INVALID_RESET = "Invalid or expired reset token"


class PasswordResetService(AbstractPasswordResetService):
    def __init__(
        self,
        users: AbstractUserRepository,
        tokens: AbstractResetTokenRepository,
        sessions: AbstractSessionRepository,
    ) -> None:
        self._users = users
        self._tokens = tokens
        self._sessions = sessions

    def request_password_reset(self, data: PasswordResetRequest) -> str | None:
        raw_user = self._users.get_by_email(data.email)
        if not raw_user:
            return None
        reset_token = secrets.token_urlsafe(32)
        self._tokens.add_password_reset_token(
            NewToken(
                id=uuid.uuid4(),
                user_id=raw_user.id,
                token_hash=hash_token(reset_token),
                expires_at=datetime.now(UTC) + RESET_TTL,
            )
        )
        return reset_token

    def reset_password(self, data: PasswordReset) -> None:
        raw_token = self._tokens.get_password_reset_token(hash_token(data.token))
        if not raw_token or as_aware(raw_token.expires_at) < datetime.now(UTC):
            raise ValidationError(INVALID_RESET)
        # Consume first (compare-and-set): of two concurrent requests with the same
        # token only one may set a password.
        if not self._tokens.mark_reset_token_used(raw_token.id):
            raise ValidationError(INVALID_RESET)
        self._users.update_password(raw_token.user_id, hash_password(data.new_password))
        self._sessions.revoke_user_tokens(raw_token.user_id)
        log.info("user.password_reset", user_id=str(raw_token.user_id))
