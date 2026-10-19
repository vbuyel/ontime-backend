"""Worker side of the AI studio: produce queued generations."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta

from core.config import settings
from services.exceptions import ExternalServiceError
from services.logging import get_logger
from services.storage.convert import conform_image, image_size
from services.storage.images import sniff_image_type
from services.storage.ports import ObjectStorage

from .base import AbstractAiCapacity, AbstractGenerationWorker
from .guard import enforce
from .ports import GeneratedImage, ImageProvider, PromptRewriter, RegionParser
from .prompts import compose_prompt, guard_elements
from .provider import FallbackProvider, PromptRejected
from .records import GenerationRecord
from .repository import AbstractAiRepository

log = get_logger(__name__)

MAX_ATTEMPTS = 3
STALE_RUNNING = timedelta(minutes=10)


@dataclass(frozen=True)
class AiModels:
    """The models a generation goes through (one argument instead of three)."""

    provider: ImageProvider
    rewriter: PromptRewriter | None = None
    region_parser: RegionParser | None = None


class GenerationWorker(AbstractGenerationWorker):
    def __init__(
        self,
        store: AbstractAiRepository,
        storage: ObjectStorage,
        models: AiModels,
        capacity: AbstractAiCapacity,
    ) -> None:
        self._store = store
        self._storage = storage
        self._provider = models.provider
        self._rewriter = models.rewriter
        self._region_parser = models.region_parser
        self._capacity = capacity

    def process_queue(self, limit: int = 5) -> int:
        done = 0
        for job in self._store.claim_queued(limit, STALE_RUNNING):
            self._run(job)
            done += 1
        return done

    def _run(self, job: GenerationRecord) -> None:
        try:
            self._produce(job)
        except PromptRejected as exc:
            self._store.finish(job.id, status="failed", error=f"rejected: {exc}"[:500])
        except Exception as exc:
            log.warning("ai.generation_failed", generation_id=str(job.id), error=str(exc))
            final = job.attempts >= MAX_ATTEMPTS
            status = "failed" if final else "queued"
            self._store.finish(job.id, status=status, error=str(exc)[:500])
            if not final:
                return
        # Retention: the client's original photos do not outlive the job.
        for key in _source_keys(job):
            self._storage.delete(key)

    def _produce(self, job: GenerationRecord) -> None:
        source = self._storage.get(job.source_storage_key) if job.source_storage_key else None
        references = [self._storage.get(key) for key in job.reference_storage_keys or []]
        image = self._generate(job, source, references)
        result = image.data
        if source is not None:
            elements = guard_elements(job.prompt, job.elements or [], job.reference_takes or [])
            result = self._guard(source, result, elements)
        self._save(job, _conform(result, source), image)

    def _generate(
        self, job: GenerationRecord, source: bytes | None, references: list[bytes]
    ) -> GeneratedImage:
        prompt = job.prompt
        # The client's words are stored as typed; only the model sees the translated form.
        if prompt.strip() and self._rewriter is not None:
            rewritten = self._rewriter.rewrite(prompt)
            log.info("ai.prompt_rewritten", original=prompt, rewritten=rewritten)
            prompt = rewritten or prompt
        takes, elements = job.reference_takes or [], job.elements or []
        prompt = compose_prompt(prompt, source is not None, takes, elements)
        if isinstance(self._provider, FallbackProvider) and self._capacity.free_tier_exhausted():
            return self._provider.generate(prompt, source, references, skip_free=True)
        return self._provider.generate(prompt, source, references)

    def _guard(self, source: bytes, result: bytes, elements: Sequence[str]) -> bytes:
        """Restore everything outside the requested elements from the client's photo."""
        if not elements:
            return result
        if self._region_parser is None:
            if settings.ai_guard_required:
                raise ExternalServiceError("No region parser is configured")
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

    def _save(self, job: GenerationRecord, data: bytes, image: GeneratedImage) -> None:
        content_type = sniff_image_type(data) or "image/png"
        extension = "jpg" if content_type == "image/jpeg" else "png"
        key = f"ai/{job.customer_id}/{job.id}.{extension}"
        self._storage.put(key, data, content_type)
        self._store.finish(job.id, status="succeeded", storage_key=key, cost=image.cost)


def _conform(result: bytes, source: bytes | None) -> bytes:
    """The result replaces the client's photo one to one: same format, same pixel size.
    (Providers differ: Cloudflare answers JPEG, OpenAI PNG, at their own resolution.)"""
    if source is None:
        return conform_image(result, content_type=None, size=None)
    return conform_image(result, content_type=sniff_image_type(source), size=image_size(source))


def _source_keys(job: GenerationRecord) -> list[str]:
    keys = [job.source_storage_key] if job.source_storage_key else []
    return keys + list(job.reference_storage_keys or [])
