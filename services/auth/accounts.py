"""The signed-in user's own account: read, change e-mail / password, close."""
from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta

from services.exceptions import AuthenticationError, ConflictError, NotFoundError, ValidationError
from services.logging import get_logger

from .base import AbstractAccountService
from .common import hash_token, to_response
from .models import UserResponse, UserUpdate
from .records import NewEmailChange, UserRecord
from .repository import AbstractUserRepository
from .security import hash_password, verify_password
from .session_repository import AbstractSessionRepository

log = get_logger(__name__)

EMAIL_CHANGE_EXPIRE_HOURS = 24


class AccountService(AbstractAccountService):
    def __init__(self, users: AbstractUserRepository, sessions: AbstractSessionRepository) -> None:
        self._users = users
        self._sessions = sessions

    def get_current_user(self, user_id: str) -> UserResponse:
        try:
            pk = uuid.UUID(user_id)
        except ValueError:
            raise NotFoundError("User not found") from None
        raw_user = self._users.get_by_id(pk)
        if not raw_user:
            raise NotFoundError("User not found")
        return to_response(raw_user)

    def update_account(self, user_id: str, data: UserUpdate) -> tuple[UserResponse, str | None]:
        """Requires the current password. Returns the user and, when an e-mail change
        was requested, the raw confirmation token (the caller mails it to ``data.email``)."""
        raw = self._users.get_by_id(uuid.UUID(user_id), with_password=True)
        if raw is None or not raw.is_active:
            raise AuthenticationError("Invalid or expired token")
        if not verify_password(data.current_password, raw.require_password()):
            raise ValidationError("Current password is incorrect")
        email_token = None
        if data.email is not None and data.email != raw.email:
            email_token = self._request_email_change(raw, data.email)
        if data.new_password is not None:
            self._change_password(raw, data.new_password)
        return self.get_current_user(user_id), email_token

    def confirm_email_change(self, token: str) -> UserResponse:
        raw = self._users.confirm_email_change(hash_token(token))
        if raw is None:
            raise ValidationError("Invalid or expired token")
        log.info("user.email_changed", user_id=str(raw.id))
        return to_response(raw)

    def delete_account(self, user_id: str) -> None:
        if not self._users.delete_account(uuid.UUID(user_id), datetime.now(UTC)):
            raise NotFoundError("User not found")
        log.info("user.deleted", user_id=user_id)

    def _request_email_change(self, raw: UserRecord, new_email: str) -> str:
        if self._users.get_by_email(new_email):
            raise ConflictError("Email already registered")
        token = secrets.token_urlsafe(32)
        self._users.add_email_change_token(
            NewEmailChange(
                id=uuid.uuid4(),
                user_id=raw.id,
                new_email=new_email,
                token_hash=hash_token(token),
                expires_at=datetime.now(UTC) + timedelta(hours=EMAIL_CHANGE_EXPIRE_HOURS),
            )
        )
        return token

    def _change_password(self, raw: UserRecord, new_password: str) -> None:
        self._users.update_password(raw.id, hash_password(new_password))
        # A new password ends every session, including this device's refresh token.
        self._sessions.revoke_user_tokens(raw.id)
        log.info("user.password_changed", user_id=str(raw.id))
