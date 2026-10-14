"""Authentication storage protocol (ISP / DIP)."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Protocol, runtime_checkable


@runtime_checkable
class UserStore(Protocol):
    # --- users -----------------------------------------------------------
    def add(
        self,
        user_id: uuid.UUID,
        organization_id: uuid.UUID | None,
        email: str,
        hashed_password: str,
        role: str = "staff",
        customer_id: uuid.UUID | None = None,
        personnel_id: uuid.UUID | None = None,
    ) -> dict: ...
    def create_business_account(
        self,
        user_id: uuid.UUID,
        organization_id: uuid.UUID,
        organization_name: str,
        timezone: str,
        email: str,
        hashed_password: str,
        address: dict | None = None,
        legal_form: str | None = None,
        unp: str | None = None,
        legal_address: dict | None = None,
        registration_date: date | None = None,
    ) -> dict:
        """Create organization + admin user in ONE transaction."""
        ...
    def create_customer_account(
        self,
        user_id: uuid.UUID,
        customer_id: uuid.UUID,
        first_name: str,
        last_name: str,
        phone: str,
        email: str,
        hashed_password: str,
    ) -> dict:
        """Create customer profile + customer user in ONE transaction."""
        ...
    def get_by_id(self, user_id: uuid.UUID, with_password: bool = False) -> dict | None: ...
    def get_by_email(self, email: str) -> dict | None: ...
    def update_last_login(self, user_id: uuid.UUID) -> None: ...
    def update_password(self, user_id: uuid.UUID, hashed_password: str) -> None: ...

    def delete_account(self, user_id: uuid.UUID, now: datetime) -> bool:
        """Close the account (anonymise a customer, refuse the last admin); False if closed."""
        ...

    # --- e-mail change ---------------------------------------------------
    def add_email_change_token(
        self,
        token_id: uuid.UUID,
        user_id: uuid.UUID,
        new_email: str,
        token_hash: str,
        expires_at: datetime,
    ) -> None: ...
    def confirm_email_change(self, token_hash: str) -> dict | None:
        """Apply the change; None for an unknown / used / expired token."""
        ...

    # --- refresh tokens --------------------------------------------------
    def add_refresh_token(self, token_id: uuid.UUID, user_id: uuid.UUID, token_hash: str, expires_at: datetime) -> dict: ...
    def get_refresh_token(self, token_hash: str) -> dict | None:
        """Return the token row even if revoked/expired (needed for reuse detection)."""
        ...
    def revoke_refresh_token(self, token_id: uuid.UUID) -> bool:
        """Atomically revoke one token. Returns False if it was already revoked."""
        ...
    def revoke_user_tokens(self, user_id: uuid.UUID) -> None: ...

    def purge_expired_tokens(self, grace: timedelta = ...) -> dict[str, int]:
        """Delete expired refresh / used-or-expired reset tokens; returns counts per table."""
        ...

    # --- password reset --------------------------------------------------
    def add_password_reset_token(self, token_id: uuid.UUID, user_id: uuid.UUID, token_hash: str, expires_at: datetime) -> dict: ...
    def get_password_reset_token(self, token_hash: str) -> dict | None: ...
    def mark_reset_token_used(self, token_id: uuid.UUID) -> bool: ...

    # --- invitations -----------------------------------------------------
    def add_invitation(
        self,
        invitation_id: uuid.UUID,
        organization_id: uuid.UUID,
        email: str,
        personnel_id: uuid.UUID,
        token_hash: str,
        expires_at: datetime,
    ) -> dict: ...
    def get_invitation(self, token_hash: str) -> dict | None: ...
    def accept_invitation(
        self, invitation_id: uuid.UUID, user_id: uuid.UUID, hashed_password: str
    ) -> dict:
        """Atomically mark the invitation accepted and create the staff user."""
        ...
