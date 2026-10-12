"""Authentication domain service."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from core.config import settings
from services.exceptions import (
    AuthenticationError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from services.logging import get_logger

from .models import (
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
from .protocols import UserStore
from .security import (
    burn_password_check,
    create_access_token,
    create_camera_ticket,
    create_refresh_token,
    decode_token,
    hash_password,
    password_fingerprint,
    verify_password,
)

if TYPE_CHECKING:
    from services.personnel.service import PersonnelService

log = get_logger(__name__)

_INVALID_REFRESH = "Invalid or expired refresh token"
EMAIL_CHANGE_EXPIRE_HOURS = 24


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _as_aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _opt_str(value: object) -> str | None:
    return str(value) if value is not None else None


class AuthService:
    def __init__(self, store: UserStore, personnel: PersonnelService | None = None) -> None:
        self._store = store
        self._personnel = personnel

    # ------------------------------------------------------------------
    # Mapping helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _to_response(raw: dict) -> UserResponse:
        return UserResponse(**AuthService._response_fields(raw))

    @staticmethod
    def _response_fields(raw: dict) -> dict:
        return {
            "id": str(raw["id"]),
            "email": raw["email"],
            "organization_id": _opt_str(raw.get("organization_id")),
            "role": raw["role"],
            "customer_id": _opt_str(raw.get("customer_id")),
            "personnel_id": _opt_str(raw.get("personnel_id")),
            "is_active": raw.get("is_active", True),
            "created_at": raw["created_at"],
        }

    # ------------------------------------------------------------------
    # Registration / onboarding
    # ------------------------------------------------------------------
    def register_business(self, data: BusinessRegister) -> UserResponse:
        """Create an organization and its first ``admin`` user atomically."""
        if self._store.get_by_email(data.email):
            raise ConflictError("Email already registered")
        raw = self._store.create_business_account(
            user_id=uuid.uuid4(),
            organization_id=uuid.uuid4(),
            organization_name=data.organization_name,
            timezone=data.timezone,
            email=data.email,
            hashed_password=hash_password(data.password),
            address=data.address.model_dump() if data.address is not None else None,
        )
        log.info("business.registered", user_id=str(raw["id"]))
        return self._to_response(raw)

    def register_customer(self, data: CustomerRegister) -> UserResponse:
        """Create a global customer profile and a ``customer`` user (no organization).

        A phone number that already has a profile is rejected: until the phone is
        verified (SMS OTP, out of MVP scope) claiming an existing profile would let
        anyone read somebody else's booking history.
        """
        if self._store.get_by_email(data.email):
            raise ConflictError("Email already registered")
        raw = self._store.create_customer_account(
            user_id=uuid.uuid4(),
            customer_id=uuid.uuid4(),
            first_name=data.first_name,
            last_name=data.last_name,
            phone=data.phone,
            email=data.email,
            hashed_password=hash_password(data.password),
        )
        log.info("customer.registered", user_id=str(raw["id"]))
        return self._to_response(raw)

    # ------------------------------------------------------------------
    # Staff invitations
    # ------------------------------------------------------------------
    def create_invitation(
        self, organization_id: str, data: InvitationCreate
    ) -> tuple[InvitationResponse, str]:
        """Invite a master to join *organization_id*. Returns (invitation, raw token)."""
        if self._personnel is None:
            raise RuntimeError("AuthService was created without a PersonnelService")
        personnel = self._personnel.get(data.personnel_id)
        if personnel.organization_id != organization_id:
            raise NotFoundError("Personnel not found")
        if self._store.get_by_email(data.email):
            raise ConflictError("Email already registered")

        raw_token = secrets.token_urlsafe(32)
        expires_at = datetime.now(UTC) + timedelta(hours=settings.invitation_expire_hours)
        raw = self._store.add_invitation(
            invitation_id=uuid.uuid4(),
            organization_id=uuid.UUID(organization_id),
            email=data.email,
            personnel_id=uuid.UUID(personnel.id),
            token_hash=_hash_token(raw_token),
            expires_at=expires_at,
        )
        invitation = InvitationResponse(
            id=str(raw["id"]),
            organization_id=str(raw["organization_id"]),
            email=raw["email"],
            personnel_id=str(raw["personnel_id"]),
            expires_at=raw["expires_at"],
        )
        return invitation, raw_token

    def accept_invitation(self, data: AcceptInvitation) -> UserResponse:
        invitation = self._store.get_invitation(_hash_token(data.token))
        if (
            invitation is None
            or invitation.get("accepted_at") is not None
            or _as_aware(invitation["expires_at"]) < datetime.now(UTC)
        ):
            raise ValidationError("Invalid or expired invitation")
        if self._store.get_by_email(invitation["email"]):
            raise ConflictError("Email already registered")

        raw = self._store.accept_invitation(
            invitation_id=invitation["id"],
            user_id=uuid.uuid4(),
            hashed_password=hash_password(data.password),
        )
        log.info("invitation.accepted", user_id=str(raw["id"]))
        return self._to_response(raw)

    # ------------------------------------------------------------------
    # Login / tokens
    # ------------------------------------------------------------------
    @staticmethod
    def _access_claims(raw_user: dict) -> dict:
        claims: dict = {
            "sub": str(raw_user["id"]),
            "role": raw_user["role"],
            "pwv": password_fingerprint(raw_user["hashed_password"]),
        }
        if raw_user.get("organization_id") is not None:
            claims["org"] = str(raw_user["organization_id"])
        return claims

    def _issue_tokens(self, raw_user: dict) -> TokenPair:
        user_id = raw_user["id"]
        access_token = create_access_token(data=self._access_claims(raw_user))
        refresh_token = create_refresh_token(data={"sub": str(user_id)})
        self._store.add_refresh_token(
            token_id=uuid.uuid4(),
            user_id=user_id,
            token_hash=_hash_token(refresh_token),
            expires_at=datetime.now(UTC) + timedelta(days=settings.refresh_token_expire_days),
        )
        return TokenPair(
            access_token=access_token, refresh_token=refresh_token, token_type="bearer"
        )

    def login(self, data: UserLogin) -> TokenPair:
        raw_user = self._store.get_by_email(data.email)
        if not raw_user or not raw_user.get("is_active", True):
            burn_password_check(data.password)
            raise ValidationError("Invalid email or password")
        if not verify_password(data.password, raw_user["hashed_password"]):
            raise ValidationError("Invalid email or password")

        self._store.update_last_login(raw_user["id"])
        log.info("user.logged_in", user_id=str(raw_user["id"]))
        return self._issue_tokens(raw_user)

    def refresh(self, data: TokenRefresh) -> TokenPair:
        """Rotate a refresh token: only the used token is revoked (other devices stay logged in).

        Presenting an already-revoked token is treated as theft: every session of
        that user is revoked (reuse detection).
        """
        payload = decode_token(data.refresh_token, "refresh")
        row = self._store.get_refresh_token(_hash_token(data.refresh_token))
        if row is None or str(row["user_id"]) != payload["sub"]:
            raise AuthenticationError(_INVALID_REFRESH)

        if row["revoked"]:
            self._store.revoke_user_tokens(row["user_id"])
            log.warning("auth.refresh_token_reuse_detected", user_id=str(row["user_id"]))
            raise AuthenticationError(_INVALID_REFRESH)
        if _as_aware(row["expires_at"]) < datetime.now(UTC):
            raise AuthenticationError(_INVALID_REFRESH)

        raw_user = self._store.get_by_id(row["user_id"], with_password=True)
        if not raw_user or not raw_user.get("is_active", True):
            raise AuthenticationError(_INVALID_REFRESH)

        # Atomic compare-and-set: of two concurrent refreshes with the same token
        # only one wins; the loser is indistinguishable from a replay.
        if not self._store.revoke_refresh_token(row["id"]):
            self._store.revoke_user_tokens(row["user_id"])
            raise AuthenticationError(_INVALID_REFRESH)

        return self._issue_tokens(raw_user)

    def logout(self, refresh_token: str) -> None:
        """Revoke a single refresh token (idempotent, never reveals validity)."""
        row = self._store.get_refresh_token(_hash_token(refresh_token))
        if row is not None and not row["revoked"]:
            self._store.revoke_refresh_token(row["id"])
            log.info("user.logged_out", user_id=str(row["user_id"]))

    def logout_everywhere(self, user_id: str) -> None:
        self._store.revoke_user_tokens(uuid.UUID(user_id))
        log.info("user.logged_out_everywhere", user_id=user_id)

    # ------------------------------------------------------------------
    # Password reset
    # ------------------------------------------------------------------
    def request_password_reset(self, data: PasswordResetRequest) -> str | None:
        raw_user = self._store.get_by_email(data.email)
        if not raw_user:
            return None

        reset_token = secrets.token_urlsafe(32)
        self._store.add_password_reset_token(
            token_id=uuid.uuid4(),
            user_id=raw_user["id"],
            token_hash=_hash_token(reset_token),
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        return reset_token

    def reset_password(self, data: PasswordReset) -> None:
        raw_token = self._store.get_password_reset_token(_hash_token(data.token))
        if not raw_token or _as_aware(raw_token["expires_at"]) < datetime.now(UTC):
            raise ValidationError("Invalid or expired reset token")

        user_id = raw_token["user_id"]
        # Consume first (compare-and-set): of two concurrent requests with the same
        # token only one may set a password.
        if not self._store.mark_reset_token_used(raw_token["id"]):
            raise ValidationError("Invalid or expired reset token")
        self._store.update_password(user_id, hash_password(data.new_password))
        self._store.revoke_user_tokens(user_id)
        log.info("user.password_reset", user_id=str(user_id))

    # ------------------------------------------------------------------
    # Account management
    # ------------------------------------------------------------------
    def update_account(self, user_id: str, data: UserUpdate) -> tuple[UserResponse, str | None]:
        """Change password and/or request an e-mail change (``PATCH /auth/me``).

        Returns the user and, when an e-mail change was requested, the raw
        confirmation token (the caller mails it to ``data.email``).
        """
        pk = uuid.UUID(user_id)
        raw = self._store.get_by_id(pk, with_password=True)
        if raw is None or not raw.get("is_active", True):
            raise AuthenticationError("Invalid or expired token")
        if not verify_password(data.current_password, raw["hashed_password"]):
            raise ValidationError("Current password is incorrect")

        email_token: str | None = None
        if data.email is not None and data.email != raw["email"]:
            if self._store.get_by_email(data.email):
                raise ConflictError("Email already registered")
            email_token = secrets.token_urlsafe(32)
            self._store.add_email_change_token(
                token_id=uuid.uuid4(),
                user_id=pk,
                new_email=data.email,
                token_hash=_hash_token(email_token),
                expires_at=datetime.now(UTC) + timedelta(hours=EMAIL_CHANGE_EXPIRE_HOURS),
            )
        if data.new_password is not None:
            self._store.update_password(pk, hash_password(data.new_password))
            # A new password ends every session, including this device's refresh token.
            self._store.revoke_user_tokens(pk)
            log.info("user.password_changed", user_id=user_id)
        return self.get_current_user(user_id), email_token

    def confirm_email_change(self, token: str) -> UserResponse:
        raw = self._store.confirm_email_change(_hash_token(token))
        if raw is None:
            raise ValidationError("Invalid or expired token")
        log.info("user.email_changed", user_id=str(raw["id"]))
        return self._to_response(raw)

    def delete_account(self, user_id: str) -> None:
        """Close the caller's account (GDPR erasure for customers)."""
        if not self._store.delete_account(uuid.UUID(user_id), datetime.now(UTC)):
            raise NotFoundError("User not found")
        log.info("user.deleted", user_id=user_id)

    # ------------------------------------------------------------------
    # Housekeeping (worker job)
    # ------------------------------------------------------------------
    def cleanup_expired_tokens(self) -> int:
        """Remove dead refresh / password-reset tokens; returns the number deleted."""
        deleted = self._store.purge_expired_tokens(timedelta(days=1))
        total = sum(deleted.values())
        if total:
            log.info("auth.tokens_purged", **deleted)
        return total

    # ------------------------------------------------------------------
    # Current user
    # ------------------------------------------------------------------
    def authenticate(self, access_token: str) -> CurrentUser:
        """Resolve an access token to an active user or raise ``AuthenticationError``."""
        payload = decode_token(access_token, "access")
        return self._active_user(payload)

    def authenticate_camera(self, ticket: str) -> CurrentUser:
        """Resolve a ``WS /stream`` ticket (see ``issue_camera_ticket``)."""
        payload = decode_token(ticket, "camera")
        raw_user = self._store.get_by_id(uuid.UUID(payload["sub"]))
        if raw_user is None or not raw_user.get("is_active", True):
            raise AuthenticationError("Invalid or expired token")
        return CurrentUser(**self._response_fields(raw_user))

    def issue_camera_ticket(self, user_id: str) -> str:
        return create_camera_ticket(user_id)

    def _active_user(self, payload: dict) -> CurrentUser:
        raw_user = self._store.get_by_id(uuid.UUID(payload["sub"]), with_password=True)
        if raw_user is None or not raw_user.get("is_active", True):
            raise AuthenticationError("Invalid or expired token")
        # A token minted before the last logout-everywhere / password / e-mail change
        # is dead.
        cutoff = raw_user.get("sessions_valid_after")
        issued = payload.get("iat")
        if cutoff is not None and (
            not isinstance(issued, int | float) or issued < _as_aware(cutoff).timestamp()
        ):
            raise AuthenticationError("Invalid or expired token")
        pwv = payload.get("pwv")
        if not isinstance(pwv, str) or not hmac.compare_digest(
            pwv, password_fingerprint(raw_user["hashed_password"])
        ):
            raise AuthenticationError("Invalid or expired token")
        return CurrentUser(**self._response_fields(raw_user))

    def get_current_user(self, user_id: str) -> UserResponse:
        try:
            pk = uuid.UUID(user_id)
        except ValueError:
            raise NotFoundError("User not found") from None
        raw_user = self._store.get_by_id(pk)
        if not raw_user:
            raise NotFoundError("User not found")
        return self._to_response(raw_user)
