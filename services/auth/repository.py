"""User / auth-token storage contract (abstract repository)."""
from __future__ import annotations

import uuid
from abc import abstractmethod
from datetime import datetime

from services.auth.records import (
    BusinessRegistration,
    CustomerRegistration,
    NewEmailChange,
    UserRecord,
)
from services.shared.base_repository import BaseRepository


class AbstractUserRepository(BaseRepository):
    """User / auth-token storage.

    Implemented by ``database.repositories.user.SqlUserRepository``.
    """

    @abstractmethod
    def create_business_account(self, new: BusinessRegistration) -> UserRecord:
        """Organization + admin user + ``user.registered`` / ``organization.registered``
        events, in ONE transaction."""

    @abstractmethod
    def create_customer_account(self, new: CustomerRegistration) -> UserRecord:
        """Customer profile + customer user (+ ``user.registered``) in ONE transaction."""

    @abstractmethod
    def get_by_id(self, user_id: uuid.UUID, with_password: bool = False) -> UserRecord | None:
        ...

    @abstractmethod
    def get_by_email(self, email: str) -> UserRecord | None:
        ...

    @abstractmethod
    def update_last_login(self, user_id: uuid.UUID) -> None:
        ...

    @abstractmethod
    def update_password(self, user_id: uuid.UUID, hashed_password: str) -> None:
        ...

    @abstractmethod
    def delete_account(self, user_id: uuid.UUID, now: datetime) -> bool:
        """Close an account (``DELETE /auth/me``); ``False`` if it is already closed."""

    @abstractmethod
    def add_email_change_token(self, new: NewEmailChange) -> None:
        ...

    @abstractmethod
    def confirm_email_change(self, token_hash: str) -> UserRecord | None:
        """Apply a pending e-mail change; ``None`` for an unknown / used / expired token."""
