"""Helpers shared by the authentication services."""
from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Any

from .models import UserResponse
from .records import UserRecord


def hash_token(token: str) -> str:
    """Only this digest of a refresh / one-time token is ever stored."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def as_aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def user_fields(raw: UserRecord) -> dict[str, Any]:
    """The public fields of a user (``UserResponse`` / ``CurrentUser``); never the hash."""
    fields = raw.to_api_dict()
    fields.pop("hashed_password", None)
    return fields


def to_response(raw: UserRecord) -> UserResponse:
    return UserResponse(**user_fields(raw))
