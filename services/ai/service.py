"""AI Camera: visualise the outcome of a service from a text prompt and/or the client's photo.

The model does ONLY what the client asked for:

* text alone -> an image of exactly those words (translated, never embellished);
* a photo -> that photo with only the requested change; every reference photo carries an
  explicit list of the elements to take from it, and ``guard`` restores the rest of the
  client's photo pixel for pixel wherever the element can be located.

* flow: upload a photo (presigned) -> queue a generation -> poll the result; no live stream;
* needs an active customer subscription (Stripe; status mirrored from webhooks);
* quotas (A.15: 70 / month, plus a daily cap) are checked under a row lock;
* generation takes 10-30 s -> a queue processed by the worker (``GenerationWorker``);
* a client photo is biometric data: explicit consent is required and the uploaded original
  is deleted as soon as the job finishes.
"""
from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any

from core.config import settings
from services.exceptions import (
    NotFoundError,
    PaymentRequiredError,
    QuotaExceededError,
    ValidationError,
)
from services.storage.ports import ObjectStorage
from services.storage.service import new_upload, validate_uploaded_image

from .base import AbstractAiCapacity, AbstractAiService, AbstractAiSubscriptionService
from .models import Generation, GenerationCreate
from .quota import QuotaExceeded
from .records import GenerationQuota, GenerationRecord, NewGeneration
from .repository import AbstractAiRepository

# A deliberately small first line of defence; the provider has its own safety system.
_BLOCKED = re.compile(r"\b(nude|naked|nsfw|porn|gore|child\s*abuse)\b", re.IGNORECASE)


class AiService(AbstractAiService):
    def __init__(
        self,
        store: AbstractAiRepository,
        storage: ObjectStorage,
        subscriptions: AbstractAiSubscriptionService,
        capacity: AbstractAiCapacity,
    ) -> None:
        self._store = store
        self._storage = storage
        self._subscriptions = subscriptions
        self._capacity = capacity

    def status(self, customer_id: str) -> dict[str, Any]:
        pk = uuid.UUID(customer_id)
        usage = self._store.usage(pk, datetime.now(UTC))
        return {
            "active": self._subscriptions.has_access(pk),
            "price_amount": settings.ai_result_amount,
            "currency": settings.ai_result_currency,
            "monthly_quota": settings.ai_monthly_quota,
            "used_this_month": usage.used_this_month,
            "daily_quota": settings.ai_daily_quota,
            "used_today": usage.used_today,
            "capacity_available": self._capacity.available(),
        }

    def upload_url(self, customer_id: str, content_type: str) -> dict[str, Any]:
        return new_upload(_prefix(customer_id), content_type, self._storage)

    def create(self, customer_id: str, data: GenerationCreate) -> Generation:
        pk = uuid.UUID(customer_id)
        if not self._subscriptions.has_access(pk):
            raise PaymentRequiredError("An active AI subscription is required")
        if _BLOCKED.search(data.prompt):
            raise ValidationError("This prompt is not allowed")
        if data.source_storage_key:
            self._check_photos(customer_id, data)
        # The cap protects the free allowance only: with a local GPU / paid provider behind it
        # the job is accepted and the worker skips the exhausted free tier.
        if not self._capacity.available():
            raise QuotaExceededError("AI capacity for today is used up, try again tomorrow")
        return to_model(self._queue(pk, data), self._storage)

    def get(self, customer_id: str, generation_id: str) -> Generation:
        try:
            row = self._store.get_generation(uuid.UUID(generation_id))
        except ValueError:
            row = None
        if row is None or str(row.customer_id) != customer_id:
            raise NotFoundError("Generation not found")
        return to_model(row, self._storage)

    def _check_photos(self, customer_id: str, data: GenerationCreate) -> None:
        keys = [item.storage_key for item in data.references]
        if not data.consent_photo_processing:
            raise ValidationError("Consent to process the photo is required")
        if len(set(keys)) != len(keys):
            raise ValidationError("Each reference photo can be added only once")
        if data.source_storage_key in keys:
            raise ValidationError("A reference photo must differ from the main photo")
        for key in [data.source_storage_key, *keys]:
            validate_uploaded_image(self._storage, str(key), _prefix(customer_id))

    def _queue(self, customer_id: uuid.UUID, data: GenerationCreate) -> GenerationRecord:
        new = NewGeneration(
            customer_id=customer_id,
            service_id=uuid.UUID(data.service_id) if data.service_id else None,
            prompt=data.prompt.strip(),
            source_storage_key=data.source_storage_key,
            reference_storage_keys=[item.storage_key for item in data.references],
            reference_takes=[list(item.take) for item in data.references],
            elements=list(data.elements),
        )
        quota = GenerationQuota(
            daily=settings.ai_daily_quota, monthly=settings.ai_monthly_quota, now=datetime.now(UTC)
        )
        try:
            return self._store.create_generation(new, quota)
        except QuotaExceeded as exc:
            raise QuotaExceededError(f"The {exc.scope} AI quota is used up") from None


def _prefix(customer_id: str) -> str:
    return f"ai-src/{customer_id}/"


def to_model(row: GenerationRecord, storage: ObjectStorage) -> Generation:
    # Personal media: a short-lived signed link, never the public bucket path.
    url = storage.url(row.storage_key, private=True) if row.storage_key else None
    return Generation(
        id=str(row.id),
        status=row.status,
        prompt=row.prompt,
        result_url=url,
        error=row.error,
        created_at=row.created_at,
    )
