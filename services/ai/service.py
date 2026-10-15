"""AI Result: visualise the outcome of a service from a text prompt and/or the client's photo.

The model does ONLY what the client asked for:

* text alone -> an image of exactly those words (translated, never embellished);
* a photo -> that photo with only the requested change; every reference photo carries an
  explicit list of the elements to take from it, and ``guard`` restores the rest of the
  client's photo pixel for pixel wherever the element can be located.

* flow: upload a photo (presigned) -> queue a generation -> poll the result; no live stream;
* needs an active customer subscription (Stripe; status mirrored from webhooks);
* quotas (A.15: 70 / month, plus a daily cap) are checked under a row lock;
* generation takes 10-30 s -> a queue processed by the worker, never an API thread;
* a client photo is biometric data: explicit consent is required and the uploaded original
  is deleted as soon as the job finishes.
"""
from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints, model_validator

from core.config import settings
from database.repositories.ai import QuotaExceeded
from services.exceptions import (
    ConflictError,
    ExternalServiceError,
    NotFoundError,
    PaymentRequiredError,
    QuotaExceededError,
    ValidationError,
)
from services.logging import get_logger
from services.payments.protocols import PaymentGateway
from services.storage.convert import conform_image, image_size
from services.storage.images import sniff_image_type
from services.storage.service import StorageService, new_upload, validate_uploaded_image

from .elements import ELEMENTS, Element, phrase_list
from .guard import RegionParser, enforce
from .provider import FallbackProvider, ImageProvider, PromptRejected
from .rewriter import PromptRewriter

log = get_logger(__name__)

MAX_ATTEMPTS = 3
# FLUX.2 takes four input images in all: the client's photo plus three references.
MAX_REFERENCES = 3
MIN_PROMPT = 3
STALE_RUNNING = timedelta(minutes=10)
# A deliberately small first line of defence; the provider has its own safety system.
_BLOCKED = re.compile(r"\b(nude|naked|nsfw|porn|gore|child\s*abuse)\b", re.IGNORECASE)


class ReferenceInput(BaseModel):
    """An extra photo and exactly which elements of it to take: nothing else is copied."""

    storage_key: Annotated[str, StringConstraints(max_length=500)]
    take: list[Element] = Field(min_length=1, max_length=len(ELEMENTS))

    @model_validator(mode="after")
    def _unique(self) -> ReferenceInput:
        self.take = list(dict.fromkeys(self.take))
        return self


class GenerationCreate(BaseModel):
    # Optional when a reference says what to take from it (see ``_check_request``).
    prompt: str = Field(default="", max_length=1000)
    service_id: str | None = None
    # Without a photo the request is plain text-to-image.
    source_storage_key: str | None = Field(default=None, max_length=500)
    # Extra photos to take one element each from; the client's photo stays the base.
    references: list[ReferenceInput] = Field(default_factory=list, max_length=MAX_REFERENCES)
    # What the words are about, when the client knows: lets the rest of the photo be locked.
    elements: list[Element] = Field(default_factory=list, max_length=len(ELEMENTS))
    # Required when a photo is used (biometric data).
    consent_photo_processing: bool = False

    @model_validator(mode="after")
    def _check_request(self) -> GenerationCreate:
        if not self.references and len(self.prompt.strip()) < MIN_PROMPT:
            raise ValueError(f"Describe the look in at least {MIN_PROMPT} characters")
        if not self.source_storage_key and (self.references or self.elements):
            raise ValueError("Reference photos and elements need your own photo")
        self.elements = list(dict.fromkeys(self.elements))
        return self


class Generation(BaseModel):
    id: str
    status: str
    prompt: str
    result_url: str | None = None
    error: str | None = None
    created_at: datetime


def compose_prompt(
    prompt: str,
    has_photo: bool,
    takes: Sequence[Sequence[str]] = (),
    elements: Sequence[str] = (),
) -> str:
    """Wrap the client's words so the model changes ONLY what they asked for.

    Without a photo it is plain text-to-image, so the words go as they are. With a photo the
    model is told to keep every other detail of it unchanged; ``takes`` holds, per reference
    photo (image 2, 3, ...), the elements to copy from it and nothing more.
    """
    if not has_photo:
        return prompt
    changes = [prompt.strip()] if prompt.strip() else []
    for number, wanted in enumerate(takes, start=2):
        changes.append(f"from image {number} take only the {phrase_list(wanted)}")
    # Kept short on purpose: a long preservation list drowns the one change a small model
    # has to make, and it then hands back the photo nearly untouched.
    lines = [
        f"Edit the photo. Change ONLY this: {'; '.join(changes)}",
        "Keep everything else exactly as in the original photo: the same person, face, "
        "expression, pose, clothing, background, lighting and framing.",
    ]
    if elements:
        lines.insert(1, f"Only the {phrase_list(elements)} may change.")
    if takes:
        lines.append(
            "The first image is the client's photo to edit. The other images are references "
            "only: copy from them just what is listed above, never the person, face or "
            "background."
        )
    return "\n\n".join(lines)


def guard_elements(prompt: str, elements: Sequence[str], takes: Sequence[Sequence[str]]) -> list[str]:
    """The elements the whole request is about, or ``[]`` when that is not fully known.

    Free words alone say nothing about which part of the photo they touch; locking the photo
    to the reference elements would then undo whatever else the words asked for.
    """
    if prompt.strip() and not elements:
        return []
    merged = [*elements, *(item for wanted in takes for item in wanted)]
    return list(dict.fromkeys(merged))


class AiService:
    def __init__(
        self,
        store: Any,
        gateway: PaymentGateway,
        storage: StorageService,
        provider: ImageProvider,
        rewriter: PromptRewriter | None = None,
        region_parser: RegionParser | None = None,
    ) -> None:
        self._store = store
        self._gateway = gateway
        self._storage = storage
        self._provider = provider
        self._rewriter = rewriter
        self._region_parser = region_parser

    # --- subscription (Stripe Checkout, status from webhooks) ---
    def subscription_checkout(self, customer_id: str) -> str:
        if not settings.stripe_ai_price_id:
            raise ConflictError("The AI subscription is not available")
        pk = uuid.UUID(customer_id)
        info = self._store.customer_stripe(pk)
        if info is None:
            raise NotFoundError("Customer not found")
        stripe_id = info["stripe_customer_id"]
        if not stripe_id:
            created = self._gateway.create_customer(
                email=info["email"],
                name=info["name"],
                metadata={"customer_id": customer_id},
                idempotency_key=f"customer:{customer_id}",
            )
            stripe_id = self._store.set_customer_stripe_id(pk, created)
        return self._gateway.create_subscription_checkout(
            customer_id=stripe_id,
            price_id=settings.stripe_ai_price_id,
            success_url=f"{settings.frontend_url}/ai?subscribed=1",
            cancel_url=f"{settings.frontend_url}/ai",
            metadata={"kind": "ai", "customer_id": customer_id},
        )

    def on_subscription_event(self, obj: dict[str, Any]) -> None:
        customer_id = (obj.get("metadata") or {}).get("customer_id")
        if not customer_id:
            return
        period_end = obj.get("current_period_end")
        if period_end is None:
            items = (obj.get("items") or {}).get("data") or []
            period_end = items[0].get("current_period_end") if items else None
        self._store.upsert_subscription(
            uuid.UUID(customer_id),
            obj["id"],
            obj.get("status", "canceled"),
            datetime.fromtimestamp(period_end, UTC) if period_end else None,
        )

    def status(self, customer_id: str) -> dict[str, Any]:
        pk = uuid.UUID(customer_id)
        usage = self._store.usage(pk, datetime.now(UTC))
        return {
            "active": self._has_access(pk),
            "price_amount": settings.ai_result_amount,
            "currency": settings.ai_result_currency,
            "monthly_quota": settings.ai_monthly_quota,
            "used_this_month": usage["used_this_month"],
            "daily_quota": settings.ai_daily_quota,
            "used_today": usage["used_today"],
            # False when the shared free allowance is gone and no other provider can take over.
            "capacity_available": not (
                self._free_tier_exhausted() and not self._has_non_free_provider()
            ),
        }

    def _has_access(self, customer_id: uuid.UUID) -> bool:
        # The waiver exists so the flow can be tried before Stripe is configured; it can
        # never apply in production.
        if not settings.ai_subscription_required and not settings.is_production:
            return True
        return self._store.active_subscription(customer_id) is not None

    # --- generations ---
    def upload_url(self, customer_id: str, content_type: str) -> dict[str, Any]:
        return new_upload(f"ai-src/{customer_id}/", content_type, self._storage)

    def create(self, customer_id: str, data: GenerationCreate) -> Generation:
        pk = uuid.UUID(customer_id)
        if not self._has_access(pk):
            raise PaymentRequiredError("An active AI subscription is required")
        if _BLOCKED.search(data.prompt):
            raise ValidationError("This prompt is not allowed")
        prefix = f"ai-src/{customer_id}/"
        references = list(data.references)
        keys = [item.storage_key for item in references]
        if data.source_storage_key:
            if not data.consent_photo_processing:
                raise ValidationError("Consent to process the photo is required")
            if len(set(keys)) != len(keys):
                raise ValidationError("Each reference photo can be added only once")
            if data.source_storage_key in keys:
                raise ValidationError("A reference photo must differ from the main photo")
            validate_uploaded_image(self._storage, data.source_storage_key, prefix)
            for key in keys:
                validate_uploaded_image(self._storage, key, prefix)
        # The cap protects the free allowance only: with a local GPU / paid provider behind it
        # the job is accepted and the worker skips the exhausted free tier.
        if self._free_tier_exhausted() and not self._has_non_free_provider():
            raise QuotaExceededError("AI capacity for today is used up, try again tomorrow")
        try:
            row = self._store.create_generation(
                pk,
                uuid.UUID(data.service_id) if data.service_id else None,
                data.prompt.strip(),
                data.source_storage_key,
                keys,
                [item.take for item in references],
                data.elements,
                settings.ai_daily_quota,
                settings.ai_monthly_quota,
                datetime.now(UTC),
            )
        except QuotaExceeded as exc:
            raise QuotaExceededError(f"The {exc.scope} AI quota is used up") from None
        return self._to_model(row)

    def _free_tier_exhausted(self) -> bool:
        limit = settings.ai_global_daily_limit
        if not limit:
            return False
        day_start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        # Approximate on purpose: a few parallel requests may overshoot by a handful.
        return self._store.global_usage(day_start) >= limit

    def _has_non_free_provider(self) -> bool:
        if isinstance(self._provider, FallbackProvider):
            return self._provider.has_non_free
        return not getattr(self._provider, "free_tier", False)

    def _generate(
        self,
        prompt: str,
        source: bytes | None,
        references: list[bytes],
        takes: Sequence[Sequence[str]] = (),
        elements: Sequence[str] = (),
    ):
        # The client's words are stored as typed; only the model sees the translated form.
        if prompt.strip() and self._rewriter is not None:
            rewritten = self._rewriter.rewrite(prompt)
            log.info("ai.prompt_rewritten", original=prompt, rewritten=rewritten)
            prompt = rewritten or prompt
        prompt = compose_prompt(prompt, source is not None, takes, elements)
        if isinstance(self._provider, FallbackProvider) and self._free_tier_exhausted():
            return self._provider.generate(prompt, source, references, skip_free=True)
        return self._provider.generate(prompt, source, references)

    def _guard(self, source: bytes, result: bytes, elements: Sequence[str]) -> bytes:
        """Restore everything outside the requested elements from the client's photo."""
        if self._region_parser is None or not elements:
            return result
        try:
            guarded = enforce(source, result, elements, self._region_parser)
        except ExternalServiceError as exc:
            if settings.ai_guard_required:
                raise
            log.warning("ai.guard_unavailable", error=str(exc))
            return result
        if guarded is None:
            log.info("ai.guard_skipped", elements=list(elements))
            return result
        return guarded

    def get(self, customer_id: str, generation_id: str) -> Generation:
        try:
            row = self._store.get_generation(uuid.UUID(generation_id))
        except ValueError:
            row = None
        if row is None or str(row["customer_id"]) != customer_id:
            raise NotFoundError("Generation not found")
        return self._to_model(row)

    # --- worker ---
    def process_queue(self, limit: int = 5) -> int:
        done = 0
        for job in self._store.claim_queued(limit, STALE_RUNNING):
            self._run(job)
            done += 1
        return done

    def _run(self, job: dict) -> None:
        source: bytes | None = None
        reference_keys: list[str] = job.get("reference_storage_keys") or []
        try:
            if job["source_storage_key"]:
                source = self._storage.get(job["source_storage_key"])
            references = [self._storage.get(key) for key in reference_keys]
            takes = job.get("reference_takes") or []
            elements = job.get("elements") or []
            image = self._generate(job["prompt"], source, references, takes, elements)
            result = image.data
            if source is not None:
                result = self._guard(
                    source, result, guard_elements(job["prompt"], elements, takes)
                )
            # The result replaces the client's photo one to one: same format, same pixel size.
            # (Providers differ: Cloudflare answers JPEG, OpenAI PNG, at their own resolution.)
            data = conform_image(
                result,
                content_type=sniff_image_type(source) if source else None,
                size=image_size(source) if source else None,
            )
            content_type = sniff_image_type(data) or "image/png"
            extension = "jpg" if content_type == "image/jpeg" else "png"
            key = f"ai/{job['customer_id']}/{job['id']}.{extension}"
            self._storage.put(key, data, content_type)
            self._store.finish(job["id"], status="succeeded", storage_key=key, cost=image.cost)
        except PromptRejected as exc:
            self._store.finish(job["id"], status="failed", error=f"rejected: {exc}"[:500])
        except Exception as exc:
            log.warning("ai.generation_failed", generation_id=str(job["id"]), error=str(exc))
            final = job["attempts"] >= MAX_ATTEMPTS
            self._store.finish(
                job["id"], status="failed" if final else "queued", error=str(exc)[:500]
            )
            if not final:
                return
        # Retention: the client's original photos do not outlive the job.
        if job["source_storage_key"]:
            self._storage.delete(job["source_storage_key"])
        for key in reference_keys:
            self._storage.delete(key)

    def _to_model(self, row: dict) -> Generation:
        return Generation(
            id=str(row["id"]),
            status=row["status"],
            prompt=row["prompt"],
            # Personal media: a short-lived signed link, never the public bucket path.
            result_url=(
                self._storage.url(row["storage_key"], private=True)
                if row.get("storage_key")
                else None
            ),
            error=row.get("error"),
            created_at=row["created_at"],
        )
