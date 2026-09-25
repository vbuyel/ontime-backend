"""Authentication domain service."""
from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

from services.exceptions import ConflictError, NotFoundError, ValidationError
from services.logging import get_logger

from .models import (
    PasswordReset,
    PasswordResetRequest,
    TokenPair,
    TokenRefresh,
    UserCreate,
    UserLogin,
    UserResponse,
)
from .protocols import UserStore
from .security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)

log = get_logger(__name__)

class AuthService:
    def __init__(self, store: UserStore) -> None:
        self._store = store

    @staticmethod
    def _to_response(raw: dict) -> UserResponse:
        return UserResponse(
            id=str(raw["id"]),
            email=raw["email"],
            organization_id=str(raw["organization_id"]),
            role=raw["role"],
            is_active=raw.get("is_active", True),
            created_at=raw["created_at"],
        )

    def register(self, data: UserCreate) -> UserResponse:
        if self._store.get_by_email(data.email):
            raise ConflictError("Email already registered")

        hashed_password = hash_password(data.password)
        user_id = uuid.uuid4()
        organization_id = uuid.UUID(data.organization_id)
        
        raw_user = self._store.add(
            user_id=user_id,
            organization_id=organization_id,
            email=data.email,
            hashed_password=hashed_password,
            role=data.role
        )
        
        log.info("user.registered", user_id=str(user_id), email=data.email)
        return self._to_response(raw_user)

    def login(self, data: UserLogin) -> TokenPair:
        raw_user = self._store.get_by_email(data.email)
        if not raw_user or not raw_user.get("is_active", True):
            raise ValidationError("Invalid email or password")
            
        if not verify_password(data.password, raw_user["hashed_password"]):
            raise ValidationError("Invalid email or password")
            
        user_id = raw_user["id"]
        self._store.update_last_login(user_id)
        
        access_token = create_access_token(
            data={"sub": str(user_id), "org": str(raw_user["organization_id"]), "role": raw_user["role"]}
        )
        
        refresh_token = create_refresh_token(
            data={"sub": str(user_id)}
        )
        
        token_hash = hashlib.sha256(refresh_token.encode("utf-8")).hexdigest()
        expires_at = datetime.now(UTC) + timedelta(days=7)
        
        self._store.add_refresh_token(
            token_id=uuid.uuid4(),
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at
        )
        
        log.info("user.logged_in", user_id=str(user_id))
        
        return TokenPair(
            access_token=access_token,
            refresh_token=refresh_token,
            token_type="bearer"
        )

    def refresh(self, data: TokenRefresh) -> TokenPair:
        token_hash = hashlib.sha256(data.refresh_token.encode("utf-8")).hexdigest()
        raw_token = self._store.get_refresh_token(token_hash)
        
        if not raw_token:
            raise ValidationError("Invalid or expired refresh token")
            
        expires_at = raw_token.get("expires_at")
        if expires_at:
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=UTC)
            if expires_at < datetime.now(UTC):
                raise ValidationError("Invalid or expired refresh token")
            
        payload = decode_token(data.refresh_token)
        user_id_str = payload.get("sub")
        if not user_id_str:
            raise ValidationError("Invalid or expired refresh token")
            
        user_id = uuid.UUID(user_id_str)
        self._store.revoke_user_tokens(user_id)
        
        raw_user = self._store.get_by_id(user_id)
        if not raw_user:
            raise ValidationError("Invalid or expired refresh token")
            
        access_token = create_access_token(
            data={"sub": str(user_id), "org": str(raw_user["organization_id"]), "role": raw_user["role"]}
        )
        
        new_refresh_token = create_refresh_token(
            data={"sub": str(user_id)}
        )
        
        new_token_hash = hashlib.sha256(new_refresh_token.encode("utf-8")).hexdigest()
        new_expires_at = datetime.now(UTC) + timedelta(days=7)
        
        self._store.add_refresh_token(
            token_id=uuid.uuid4(),
            user_id=user_id,
            token_hash=new_token_hash,
            expires_at=new_expires_at
        )
        
        return TokenPair(
            access_token=access_token,
            refresh_token=new_refresh_token,
            token_type="bearer"
        )

    def request_password_reset(self, data: PasswordResetRequest) -> str | None:
        raw_user = self._store.get_by_email(data.email)
        if not raw_user:
            return None
            
        reset_token = uuid.uuid4().hex
        token_hash = hashlib.sha256(reset_token.encode("utf-8")).hexdigest()
        expires_at = datetime.now(UTC) + timedelta(hours=1)
        
        self._store.add_password_reset_token(
            token_id=uuid.uuid4(),
            user_id=raw_user["id"],
            token_hash=token_hash,
            expires_at=expires_at
        )
        
        return reset_token

    def reset_password(self, data: PasswordReset) -> None:
        token_hash = hashlib.sha256(data.token.encode("utf-8")).hexdigest()
        raw_token = self._store.get_password_reset_token(token_hash)
        
        if not raw_token:
            raise ValidationError("Invalid or expired reset token")
            
        expires_at = raw_token.get("expires_at")
        if expires_at:
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=UTC)
            if expires_at < datetime.now(UTC):
                raise ValidationError("Invalid or expired reset token")
            
        hashed_password = hash_password(data.new_password)
        user_id = raw_token["user_id"]
        
        self._store.update_password(user_id, hashed_password)
        self._store.mark_reset_token_used(raw_token["id"])
        self._store.revoke_user_tokens(user_id)
        
        log.info("user.password_reset", user_id=str(user_id))

    def get_current_user(self, user_id: str) -> UserResponse:
        raw_user = self._store.get_by_id(uuid.UUID(user_id))
        if not raw_user:
            raise NotFoundError("User not found")
        return self._to_response(raw_user)
