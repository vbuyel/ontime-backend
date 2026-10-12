"""Password hashing and JWT token utilities."""
from __future__ import annotations

import hashlib
import hmac
import uuid
from datetime import UTC, datetime, timedelta
from functools import cache
from typing import Any, Literal

import bcrypt
import jwt

from core.config import settings
from services.exceptions import AuthenticationError

TokenType = Literal["access", "refresh", "camera"]

CAMERA_TICKET_TTL = timedelta(minutes=10)


def hash_password(password: str) -> str:
    salt = bcrypt.gensalt()
    hashed = bcrypt.hashpw(password.encode("utf-8"), salt)
    return hashed.decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
    except ValueError:
        return False


@cache
def _dummy_hash() -> str:
    return hash_password(uuid.uuid4().hex)


def burn_password_check(plain_password: str) -> None:
    """Spend the same bcrypt time as a real check, so an unknown e-mail is not
    distinguishable from a wrong password by response time (account enumeration)."""
    verify_password(plain_password, _dummy_hash())


def password_fingerprint(hashed_password: str) -> str:
    """Short keyed tag of the current password hash, carried in access tokens.

    A password change or reset alters the hash, so every access token issued
    before it stops validating at once instead of living until ``exp``.
    """
    digest = hmac.new(
        settings.secret_key.encode("utf-8"), hashed_password.encode("utf-8"), hashlib.sha256
    )
    return digest.hexdigest()[:16]


def _encode(data: dict[str, Any], token_type: TokenType, expires_delta: timedelta) -> str:
    to_encode = data.copy()
    now = datetime.now(UTC)
    to_encode.update(
        {
            # Sub-second on purpose: the session cut-off compares against it exactly.
            "iat": now.timestamp(),
            "exp": now + expires_delta,
            "type": token_type,
            "jti": uuid.uuid4().hex,
        }
    )
    return jwt.encode(to_encode, settings.secret_key, algorithm=settings.jwt_algorithm)


def create_access_token(data: dict[str, Any], expires_minutes: int | None = None) -> str:
    return _encode(
        data,
        "access",
        timedelta(minutes=expires_minutes or settings.access_token_expire_minutes),
    )


def create_refresh_token(data: dict[str, Any], expires_days: int | None = None) -> str:
    return _encode(
        data,
        "refresh",
        timedelta(days=expires_days or settings.refresh_token_expire_days),
    )


def create_camera_ticket(user_id: str) -> str:
    """Short-lived credential for ``WS /stream``. Browsers cannot set headers on a
    WebSocket handshake, so it travels in the query string — hence its own token type
    (useless against the REST API) and a short lifetime."""
    return _encode({"sub": user_id}, "camera", CAMERA_TICKET_TTL)


def decode_token(token: str, expected_type: TokenType) -> dict[str, Any]:
    """Decode and validate a JWT.

    Verifies the signature, ``exp``, the token ``type`` (so a refresh token can
    never be used as an access token and vice versa) and that ``sub`` is a UUID.
    Any failure raises :class:`AuthenticationError` (HTTP 401).
    """
    try:
        payload = jwt.decode(
            token,
            settings.secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["exp", "sub", "type"]},
        )
    except jwt.InvalidTokenError:
        raise AuthenticationError("Invalid or expired token") from None

    if payload.get("type") != expected_type:
        raise AuthenticationError("Invalid token type")
    try:
        uuid.UUID(str(payload["sub"]))
    except ValueError:
        raise AuthenticationError("Invalid token subject") from None
    return payload
