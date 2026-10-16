"""Abstract classes of the authentication domain (implementations live next to them)."""
from __future__ import annotations

from abc import abstractmethod

from services.auth.models import (
    AcceptInvitation,
    BusinessRegister,
    CurrentUser,
    CustomerRegister,
    InvitationCreate,
    InvitationResponse,
    PasswordReset,
    PasswordResetRequest,
    TokenPair,
    TokenRefresh,
    UserLogin,
    UserResponse,
    UserUpdate,
)
from services.shared.base_service import BaseService


class AbstractRegistrationService(BaseService):
    @abstractmethod
    def register_business(self, data: BusinessRegister) -> UserResponse:
        """Create an organization and its first ``admin`` user atomically."""

    @abstractmethod
    def register_customer(self, data: CustomerRegister) -> UserResponse:
        """Create a global customer profile and a ``customer`` user (no organization)."""


class AbstractInvitationService(BaseService):
    @abstractmethod
    def create_invitation(
        self, organization_id: str, data: InvitationCreate
    ) -> tuple[InvitationResponse, str]:
        """Invite a master to join *organization_id*. Returns (invitation, raw token)."""

    @abstractmethod
    def accept_invitation(self, data: AcceptInvitation) -> UserResponse: ...


class AbstractSessionService(BaseService):
    """Sign-in, token rotation, sign-out and access-token checks."""

    @abstractmethod
    def login(self, data: UserLogin) -> TokenPair: ...

    @abstractmethod
    def refresh(self, data: TokenRefresh) -> TokenPair: ...

    @abstractmethod
    def logout(self, refresh_token: str) -> None: ...

    @abstractmethod
    def logout_everywhere(self, user_id: str) -> None: ...

    @abstractmethod
    def authenticate(self, access_token: str) -> CurrentUser:
        """Resolve an access token to an active user or raise ``AuthenticationError``."""

    @abstractmethod
    def cleanup_expired_tokens(self) -> int:
        """Remove dead refresh / one-time tokens; returns the number deleted."""


class AbstractPasswordResetService(BaseService):
    @abstractmethod
    def request_password_reset(self, data: PasswordResetRequest) -> str | None:
        """The raw reset token to mail, or ``None`` for an unknown address."""

    @abstractmethod
    def reset_password(self, data: PasswordReset) -> None: ...


class AbstractAccountService(BaseService):
    """The signed-in user's own account."""

    @abstractmethod
    def get_current_user(self, user_id: str) -> UserResponse: ...

    @abstractmethod
    def update_account(self, user_id: str, data: UserUpdate) -> tuple[UserResponse, str | None]:
        """Change the password and/or request an e-mail change (returns its raw token)."""

    @abstractmethod
    def confirm_email_change(self, token: str) -> UserResponse: ...

    @abstractmethod
    def delete_account(self, user_id: str) -> None:
        """Close the caller's account (GDPR erasure for customers)."""
