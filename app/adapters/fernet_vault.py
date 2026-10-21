import json
from typing import Any

from cryptography.fernet import Fernet

from app.domain.ports import CredentialVault


class FernetVault(CredentialVault):
    def __init__(self, key: str) -> None:
        self.fernet = Fernet(key)

    def seal(self, data: dict[str, Any]) -> bytes:
        return self.fernet.encrypt(json.dumps(data).encode())

    def open(self, blob: bytes) -> dict[str, Any]:
        return json.loads(self.fernet.decrypt(blob))
