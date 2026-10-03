"""Object storage: the port, the S3 adapter and the validated-upload helper."""
from __future__ import annotations

import uuid
from typing import Any, Protocol

from core.config import settings
from services.exceptions import ConflictError, ExternalServiceError, ValidationError

from .images import ALLOWED_TYPES, sniff_image_type, strip_metadata


class StorageService(Protocol):
    def presign_upload(self, key: str, content_type: str, max_bytes: int) -> dict[str, Any]: ...
    def exists(self, key: str) -> bool: ...
    def get(self, key: str) -> bytes: ...
    def put(self, key: str, data: bytes, content_type: str) -> None: ...
    def delete(self, key: str) -> None: ...
    def url(self, key: str) -> str: ...


class S3Storage:
    """S3-compatible storage through ``boto3`` (blocking: used from API handlers that are
    sync endpoints, and from the worker)."""

    def __init__(self) -> None:
        import boto3
        from botocore.config import Config

        self._bucket = settings.s3_bucket
        self._client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url or None,
            region_name=settings.s3_region,
            aws_access_key_id=settings.s3_access_key or None,
            aws_secret_access_key=settings.s3_secret_key or None,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )

    def presign_upload(self, key: str, content_type: str, max_bytes: int) -> dict[str, Any]:
        # A presigned POST (not PUT) can enforce a size ceiling in the signed policy.
        return self._client.generate_presigned_post(
            self._bucket,
            key,
            Fields={"Content-Type": content_type},
            Conditions=[
                {"Content-Type": content_type},
                ["content-length-range", 1, max_bytes],
            ],
            ExpiresIn=settings.upload_url_ttl_seconds,
        )

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self._client.head_object(Bucket=self._bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return False
            raise ExternalServiceError("Storage unavailable") from exc
        return True

    def get(self, key: str) -> bytes:
        from botocore.exceptions import ClientError

        try:
            # Never read more than the limit + 1 byte: an oversized object is rejected below.
            obj = self._client.get_object(Bucket=self._bucket, Key=key)
            return obj["Body"].read(settings.upload_max_bytes + 1)
        except ClientError as exc:
            raise ExternalServiceError("Storage unavailable") from exc

    def put(self, key: str, data: bytes, content_type: str) -> None:
        self._client.put_object(Bucket=self._bucket, Key=key, Body=data, ContentType=content_type)

    def delete(self, key: str) -> None:
        self._client.delete_object(Bucket=self._bucket, Key=key)

    def url(self, key: str) -> str:
        if settings.s3_public_base_url:
            return f"{settings.s3_public_base_url.rstrip('/')}/{key}"
        return self._client.generate_presigned_url(
            "get_object", Params={"Bucket": self._bucket, "Key": key}, ExpiresIn=3600
        )


class UnconfiguredStorage:
    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)

        def unavailable(*args: Any, **kwargs: Any) -> Any:
            raise ExternalServiceError("Object storage is not configured")

        return unavailable


def build_storage() -> StorageService:
    if settings.s3_access_key and settings.s3_secret_key:
        return S3Storage()
    return UnconfiguredStorage()


def new_upload(prefix: str, content_type: str, storage: StorageService) -> dict[str, Any]:
    """Allocate a key under *prefix* and presign an upload for it."""
    if content_type not in ALLOWED_TYPES:
        raise ValidationError("Only JPEG and PNG images are accepted")
    ext = "jpg" if content_type == "image/jpeg" else "png"
    key = f"{prefix}{uuid.uuid4().hex}.{ext}"
    return {
        "storage_key": key,
        "upload": storage.presign_upload(key, content_type, settings.upload_max_bytes),
        "expires_in": settings.upload_url_ttl_seconds,
    }


def validate_uploaded_image(storage: StorageService, key: str, prefix: str) -> str:
    """Check an uploaded object and scrub its metadata in place; returns the content type.

    The key must live under *prefix* (nobody can attach somebody else's file), the size
    must respect the limit and the type is decided by the bytes, not the client's claim.
    """
    if not key.startswith(prefix) or ".." in key:
        raise ValidationError("Invalid storage key")
    if not storage.exists(key):
        raise ConflictError("The file was not uploaded")
    data = storage.get(key)
    if len(data) > settings.upload_max_bytes:
        storage.delete(key)
        raise ValidationError("File is too large")
    content_type = sniff_image_type(data)
    if content_type is None:
        storage.delete(key)
        raise ValidationError("Only JPEG and PNG images are accepted")
    storage.put(key, strip_metadata(data, content_type), content_type)
    return content_type
