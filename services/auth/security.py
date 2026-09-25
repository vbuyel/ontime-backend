"""Password hashing and JWT token utilities."""
from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import bcrypt
from jose import JWTError, jwt

from services.exceptions import ValidationError


def hash_password(password: str) -> str:
    salt = bcrypt.gensalt()
    hashed = bcrypt.hashpw(password.encode("utf-8"), salt)
    return hashed.decode("utf-8")

def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
    except ValueError:
        return False

def create_access_token(data: dict, expires_minutes: int = 30) -> str:
    to_encode = data.copy()
    expire = datetime.now(UTC) + timedelta(minutes=expires_minutes)
    to_encode.update({"exp": expire, "type": "access", "jti": uuid.uuid4().hex})
    encoded_jwt = jwt.encode(
        to_encode, 
        os.environ.get("SECRET_KEY", "change-me-in-production"), 
        algorithm=os.environ.get("ALGORITHM", "HS256")
    )
    return encoded_jwt

def create_refresh_token(data: dict, expires_days: int = 7) -> str:
    to_encode = data.copy()
    expire = datetime.now(UTC) + timedelta(days=expires_days)
    to_encode.update({"exp": expire, "type": "refresh", "jti": uuid.uuid4().hex})
    encoded_jwt = jwt.encode(
        to_encode, 
        os.environ.get("SECRET_KEY", "change-me-in-production"), 
        algorithm=os.environ.get("ALGORITHM", "HS256")
    )
    return encoded_jwt

def decode_token(token: str) -> dict:
    try:
        payload = jwt.decode(
            token, 
            os.environ.get("SECRET_KEY", "change-me-in-production"), 
            algorithms=[os.environ.get("ALGORITHM", "HS256")]
        )
        return payload
    except JWTError:
        raise ValidationError("Invalid or expired token") from None
