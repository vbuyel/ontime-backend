"""Object-storage port: the abstract contract every storage adapter implements."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class ObjectStorage(ABC):
    """Blob storage (S3-compatible in production, in-memory in tests)."""

    @abstractmethod
    def presign_upload(self, key: str, content_type: str, max_bytes: int) -> dict[str, Any]:
        """A presigned POST the browser uploads ``key`` with."""

    @abstractmethod
    def exists(self, key: str) -> bool: ...

    @abstractmethod
    def get(self, key: str) -> bytes: ...

    @abstractmethod
    def put(self, key: str, data: bytes, content_type: str) -> None: ...

    @abstractmethod
    def delete(self, key: str) -> None: ...

    @abstractmethod
    def url(self, key: str, private: bool = False) -> str: ...
