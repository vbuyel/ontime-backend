"""Authentication API v1 endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from api.dependencies import (
    get_account_service,
    get_current_user,
    get_invitation_service,
    get_message_queue,
    get_password_reset_service,
    get_registration_service,
    get_session_service,
)
from core.config import settings
from core.rate_limit import (
    FORGOT_PASSWORD,
    LOGIN_PER_IP,
    REGISTER,
    hit_login_email_limit,
    limiter,
)
from services.auth.accounts import EMAIL_CHANGE_EXPIRE_HOURS
from services.auth.base import (
    AbstractAccountService,
    AbstractInvitationService,
    AbstractPasswordResetService,
    AbstractRegistrationService,
    AbstractSessionService,
)
from services.auth.models import (
    AcceptInvitation,
    BusinessRegister,
    CurrentUser,
    CustomerRegister,
    EmailChangeConfirm,
    PasswordReset,
    PasswordResetRequest,
    TokenPair,
    TokenRefresh,
    UserLogin,
    UserResponse,
    UserUpdate,
)
from services.notifications.base import AbstractMessageQueue

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register/business", response_model=UserResponse, status_code=201)
@limiter.limit(REGISTER)
def register_business(
    request: Request,
    data: BusinessRegister,
    service: AbstractRegistrationService = Depends(get_registration_service),
) -> UserResponse:
    """Create an organization and its first ``admin`` in a single transaction.

    The welcome e-mail is queued by the ``user.registered`` outbox event written in
    the same transaction — no SMTP call happens in the request.
    """
    return service.register_business(data)


@router.post("/register/customer", response_model=UserResponse, status_code=201)
@limiter.limit(REGISTER)
def register_customer(
    request: Request,
    data: CustomerRegister,
    service: AbstractRegistrationService = Depends(get_registration_service),
) -> UserResponse:
    """Create a marketplace customer (profile + user, no organization)."""
    return service.register_customer(data)


@router.post("/accept-invitation", response_model=UserResponse, status_code=201)
@limiter.limit(REGISTER)
def accept_invitation(
    request: Request,
    data: AcceptInvitation,
    service: AbstractInvitationService = Depends(get_invitation_service),
) -> UserResponse:
    """Accept a staff invitation: sets the password and binds the user to the master."""
    return service.accept_invitation(data)


@router.post("/login", response_model=TokenPair)
@limiter.limit(LOGIN_PER_IP)
def login(
    request: Request,
    data: UserLogin,
    service: AbstractSessionService = Depends(get_session_service),
) -> TokenPair:
    hit_login_email_limit(data.email)
    return service.login(data)


@router.post("/refresh", response_model=TokenPair)
def refresh_token(
    data: TokenRefresh,
    service: AbstractSessionService = Depends(get_session_service),
) -> TokenPair:
    return service.refresh(data)


@router.post("/forgot-password", status_code=202)
@limiter.limit(FORGOT_PASSWORD)
def forgot_password(
    request: Request,
    data: PasswordResetRequest,
    service: AbstractPasswordResetService = Depends(get_password_reset_service),
    queue: AbstractMessageQueue = Depends(get_message_queue),
) -> dict[str, str]:
    """Queue a password reset e-mail. Always returns 202 to prevent email enumeration."""
    reset_token = service.request_password_reset(data)
    if reset_token:
        reset_link = f"{settings.frontend_url}/reset-password?token={reset_token}"
        queue.password_reset(data.email, reset_link, expiry_minutes=60)
    return {"detail": "If the email exists, a password reset link has been sent."}


@router.post("/reset-password", status_code=200)
def reset_password(
    data: PasswordReset,
    service: AbstractPasswordResetService = Depends(get_password_reset_service),
) -> dict[str, str]:
    service.reset_password(data)
    return {"detail": "Password has been reset successfully."}


@router.get("/me", response_model=UserResponse)
def read_current_user(user: CurrentUser = Depends(get_current_user)) -> UserResponse:
    return user


@router.patch("/me", response_model=UserResponse)
@limiter.limit(LOGIN_PER_IP)
def update_current_user(
    request: Request,
    data: UserUpdate,
    user: CurrentUser = Depends(get_current_user),
    service: AbstractAccountService = Depends(get_account_service),
    queue: AbstractMessageQueue = Depends(get_message_queue),
) -> UserResponse:
    """Change the password (all sessions are revoked) and/or request an e-mail change.

    Requires ``current_password``. A new e-mail takes effect only after the link sent
    to it is opened (``POST /auth/me/email/confirm``); until then the old one stays.
    """
    updated, email_token = service.update_account(user.id, data)
    if email_token is not None and data.email is not None:
        link = f"{settings.frontend_url}/confirm-email?token={email_token}"
        queue.email_change(data.email, link, EMAIL_CHANGE_EXPIRE_HOURS)
    return updated


@router.post("/me/email/confirm", response_model=UserResponse)
def confirm_email_change(
    data: EmailChangeConfirm,
    service: AbstractAccountService = Depends(get_account_service),
) -> UserResponse:
    """Open the link sent to the new address: switches the sign-in e-mail, revokes sessions."""
    return service.confirm_email_change(data.token)


@router.delete("/sessions/current", status_code=204)
def revoke_current_session(
    data: TokenRefresh,
    service: AbstractSessionService = Depends(get_session_service),
) -> None:
    """Logout: revoke the given refresh token (idempotent)."""
    service.logout(data.refresh_token)


@router.post("/sessions/revoke-all", status_code=204)
def revoke_all_sessions(
    user: CurrentUser = Depends(get_current_user),
    service: AbstractSessionService = Depends(get_session_service),
) -> None:
    """Logout everywhere: revoke every refresh token of the current user."""
    service.logout_everywhere(user.id)


@router.delete("/me", status_code=204)
def delete_current_user_account(
    user: CurrentUser = Depends(get_current_user),
    service: AbstractAccountService = Depends(get_account_service),
) -> None:
    """Close the caller's account.

    * ``customer`` — GDPR erasure: live bookings are cancelled, the profile is
      anonymised (past bookings and payments stay, without personal data);
    * ``staff`` — the account is disabled (the master's profile stays);
    * ``admin`` — refused with 409 for the last admin: delete the organization instead.
    """
    service.delete_account(user.id)
