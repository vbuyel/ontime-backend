"""Authentication API v1 endpoints."""
from __future__ import annotations

import os

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from api.dependencies import get_auth_service, get_email_service
from services.auth.models import (
    PasswordReset,
    PasswordResetRequest,
    TokenPair,
    TokenRefresh,
    UserCreate,
    UserLogin,
    UserResponse,
)
from services.auth.security import decode_token
from services.auth.service import AuthService
from services.email.service import EmailService

router = APIRouter(prefix="/auth", tags=["auth"])
security = HTTPBearer(auto_error=False)


@router.post("/register", response_model=UserResponse, status_code=201)
def register(
    data: UserCreate,
    service: AuthService = Depends(get_auth_service),
    email_service: EmailService = Depends(get_email_service),
) -> UserResponse:
    user = service.register(data)
    email_service.send_welcome_email(to_email=user.email, user_name=user.email)
    return user


@router.post("/login", response_model=TokenPair)
def login(
    data: UserLogin,
    service: AuthService = Depends(get_auth_service),
) -> TokenPair:
    return service.login(data)


@router.post("/refresh", response_model=TokenPair)
def refresh_token(
    data: TokenRefresh,
    service: AuthService = Depends(get_auth_service),
) -> TokenPair:
    return service.refresh(data)


@router.post("/forgot-password", status_code=202)
def forgot_password(
    data: PasswordResetRequest,
    service: AuthService = Depends(get_auth_service),
    email_service: EmailService = Depends(get_email_service),
) -> dict[str, str]:
    """Request a password reset email. Always returns 202 to prevent email enumeration."""
    reset_token = service.request_password_reset(data)
    if reset_token:
        frontend_url = os.environ.get("FRONTEND_URL", "http://localhost:3000")
        reset_link = f"{frontend_url}/reset-password?token={reset_token}"
        email_service.send_password_reset_email(
            to_email=data.email, reset_link=reset_link, expiry_minutes=60
        )
    return {"detail": "If the email exists, a password reset link has been sent."}


@router.post("/reset-password", status_code=200)
def reset_password(
    data: PasswordReset,
    service: AuthService = Depends(get_auth_service),
) -> dict[str, str]:
    service.reset_password(data)
    return {"detail": "Password has been reset successfully."}


@router.get("/me", response_model=UserResponse)
def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    service: AuthService = Depends(get_auth_service),
) -> UserResponse:
    if not credentials:
        raise HTTPException(status_code=401, detail="Not authenticated")
    payload = decode_token(credentials.credentials)
    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token payload")
    return service.get_current_user(user_id)


@router.delete("/sessions/current", status_code=204)
def revoke_current_session(
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> None:
    """
    Revoke current user session / refresh token (logout).

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")


@router.delete("/me", status_code=204)
def delete_current_user_account(
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> None:
    """
    Delete the current user account.

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")

