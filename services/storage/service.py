"""Object storage: the port, the S3 adapter and the validated-upload helper."""
from __future__ import annotations

import uuid
from typing import Any
from urllib.parse import urlsplit

from core.config import settings
from services.exceptions import ConflictError, ExternalServiceError, ValidationError
from services.logging import get_logger

from .images import ALLOWED_TYPES, sniff_image_type, strip_metadata
from .ports import ObjectStorage

log = get_logger(__name__)


def _s3_client(endpoint: str | None) -> Any:
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        region_name=settings.s3_region,
        aws_access_key_id=settings.s3_access_key or None,
        aws_secret_access_key=settings.s3_secret_key or None,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def _cors_rule(origins: list[str]) -> dict[str, Any]:
    return {
        "AllowedOrigins": origins,
        "AllowedMethods": ["GET", "POST", "PUT", "HEAD"],
        "AllowedHeaders": ["*"],
        "ExposeHeaders": ["ETag"],
        "MaxAgeSeconds": 3600,
    }


class S3Storage(ObjectStorage):
    """S3-compatible storage through ``boto3`` (blocking: used from API handlers that are
    sync endpoints, and from the worker)."""

    def __init__(self) -> None:

        self._bucket = settings.s3_bucket
        self._bucket_ready = False

        self._client = _s3_client(settings.s3_endpoint_url or None)
        # Signed links are opened by the browser, which cannot resolve an in-cluster host such
        # as ``rustfs``. SigV4 binds the host, so they are signed against the public one.
        public = urlsplit(settings.s3_public_base_url)
        self._public_client = (
            _s3_client(f"{public.scheme}://{public.netloc}") if public.netloc else self._client
        )

    def _ensure_bucket(self) -> None:
        """Create the bucket on first use (a fresh RustFS/MinIO volume has none)."""
        if self._bucket_ready:
            return
        from botocore.exceptions import ClientError

        try:
            self._client.head_bucket(Bucket=self._bucket)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") not in ("404", "NoSuchBucket", "NotFound"):
                raise ExternalServiceError("Storage unavailable") from exc
            try:
                self._client.create_bucket(Bucket=self._bucket)
            except ClientError as create_exc:
                raise ExternalServiceError("Storage unavailable") from create_exc
        self._apply_cors()
        self._bucket_ready = True

    def _apply_cors(self) -> None:
        """Browsers upload straight to the bucket (presigned POST): without CORS headers the
        preflight is refused and the upload dies as a bare network error."""
        from botocore.exceptions import ClientError

        origins = sorted({*settings.cors_origins, settings.frontend_url.rstrip("/")})
        if not origins:
            return
        try:
            self._client.put_bucket_cors(
                Bucket=self._bucket, CORSConfiguration={"CORSRules": [_cors_rule(origins)]}
            )
        except ClientError as exc:
            # Managed S3 may manage CORS elsewhere (console / IaC); not fatal here.
            log.warning("storage.cors_not_applied", error=str(exc)[:200])

    def presign_upload(self, key: str, content_type: str, max_bytes: int) -> dict[str, Any]:
        self._ensure_bucket()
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
        self._ensure_bucket()
        self._client.put_object(Bucket=self._bucket, Key=key, Body=data, ContentType=content_type)

    def delete(self, key: str) -> None:
        self._client.delete_object(Bucket=self._bucket, Key=key)

    def url(self, key: str, private: bool = False) -> str:
        """Public CDN link, or (``private``) a one-hour signed link for personal media."""
        if settings.s3_public_base_url and not private:
            return f"{settings.s3_public_base_url.rstrip('/')}/{key}"
        return self._public_client.generate_presigned_url(
            "get_object", Params={"Bucket": self._bucket, "Key": key}, ExpiresIn=3600
        )


class UnconfiguredStorage(ObjectStorage):
    """Stand-in when S3 credentials are missing: every call is a clear 502."""

    def presign_upload(self, key: str, content_type: str, max_bytes: int) -> dict[str, Any]:
        raise ExternalServiceError("Object storage is not configured")

    def exists(self, key: str) -> bool:
        raise ExternalServiceError("Object storage is not configured")

    def get(self, key: str) -> bytes:
        raise ExternalServiceError("Object storage is not configured")

    def put(self, key: str, data: bytes, content_type: str) -> None:
        raise ExternalServiceError("Object storage is not configured")

    def delete(self, key: str) -> None:
        raise ExternalServiceError("Object storage is not configured")

    def url(self, key: str, private: bool = False) -> str:
        raise ExternalServiceError("Object storage is not configured")


def build_storage() -> ObjectStorage:
    if settings.s3_access_key and settings.s3_secret_key:
        return S3Storage()
    return UnconfiguredStorage()


def new_upload(prefix: str, content_type: str, storage: ObjectStorage) -> dict[str, Any]:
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


def validate_uploaded_image(storage: ObjectStorage, key: str, prefix: str) -> str:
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
