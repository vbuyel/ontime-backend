import base64
import hashlib
import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from itsdangerous import BadSignature, Signer, URLSafeTimedSerializer
from itsdangerous.encoding import base64_decode, base64_encode

from app.domain.ports import TokenSigner


class ItsDangerousSigner(TokenSigner):
    def __init__(self, secret: str, salt: str) -> None:
        self.serializer = URLSafeTimedSerializer(secret, salt=salt)

    def dumps(self, payload: dict[str, Any]) -> str:
        return self.serializer.dumps(payload)

    def loads(self, token: str, max_age: int | None = None) -> dict[str, Any] | None:
        try:
            return self.serializer.loads(token, max_age=max_age)
        except BadSignature:
            return None


class CompactSigner(TokenSigner):
    """Tokens of `A-Za-z0-9_-` only (Telegram /start parameters forbid the `.` separator): base64 payload followed by a
    fixed-length signature. They never expire, so `max_age` is not supported."""

    def __init__(self, secret: str, salt: str) -> None:
        self.signer = Signer(secret, salt=salt)
        self.signature_length = len(self.signer.get_signature(b""))

    def dumps(self, payload: dict[str, Any]) -> str:
        body = base64_encode(json.dumps(payload, separators=(",", ":")))
        return (body + self.signer.get_signature(body)).decode()

    def loads(self, token: str, max_age: int | None = None) -> dict[str, Any] | None:
        if max_age is not None:
            raise ValueError("CompactSigner tokens never expire")
        body, signature = token[: -self.signature_length], token[-self.signature_length :]
        if not body or not self.signer.verify_signature(body, signature):
            return None
        return json.loads(base64_decode(body))


class SealedSigner(TokenSigner):
    """Encrypted tokens: the payload cannot be read from the link (it may carry a password hash)."""

    def __init__(self, secret: str, salt: str) -> None:
        self.fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(f"{salt}:{secret}".encode()).digest()))

    def dumps(self, payload: dict[str, Any]) -> str:
        return self.fernet.encrypt(json.dumps(payload).encode()).decode()

    def loads(self, token: str, max_age: int | None = None) -> dict[str, Any] | None:
        try:
            return json.loads(self.fernet.decrypt(token, ttl=max_age))
        except InvalidToken:
            return None
