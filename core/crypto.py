"""Symmetric encryption for secrets stored in the database (OAuth tokens).

Uses Fernet (AES-128-CBC + HMAC). The key is ``TOKEN_ENCRYPTION_KEY`` — deliberately
separate from ``SECRET_KEY`` so that rotating one does not invalidate the other.
Several comma-separated keys enable rotation: the first one encrypts, every one decrypts.
"""
from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from services.exceptions import ExternalServiceError


class TokenCipher:
    def __init__(self, keys: str) -> None:
        parts = [k.strip() for k in keys.split(",") if k.strip()]
        self._fernet = MultiFernet([Fernet(k.encode()) for k in parts]) if parts else None

    @property
    def configured(self) -> bool:
        return self._fernet is not None

    def encrypt(self, plaintext: str) -> str:
        if self._fernet is None:
            raise ExternalServiceError("TOKEN_ENCRYPTION_KEY is not configured")
        return self._fernet.encrypt(plaintext.encode()).decode()

    def decrypt(self, token: str) -> str:
        if self._fernet is None:
            raise ExternalServiceError("TOKEN_ENCRYPTION_KEY is not configured")
        try:
            return self._fernet.decrypt(token.encode()).decode()
        except InvalidToken as exc:
            raise ExternalServiceError("Stored token cannot be decrypted") from exc

    def rotate(self, token: str) -> str:
        """Re-encrypt *token* with the primary key."""
        if self._fernet is None:
            raise ExternalServiceError("TOKEN_ENCRYPTION_KEY is not configured")
        return self._fernet.rotate(token.encode()).decode()
