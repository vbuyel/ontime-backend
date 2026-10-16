"""Image-generation providers."""
from __future__ import annotations

import base64
from abc import abstractmethod
from collections.abc import Sequence
from decimal import Decimal

import httpx

from core.config import settings
from services.ai.ports import GeneratedImage, ImageProvider
from services.exceptions import ExternalServiceError
from services.logging import get_logger
from services.storage.convert import fit_size, image_size

log = get_logger(__name__)

IMAGES_URL = "https://api.openai.com/v1/images"
# Rough per-image price used for cost accounting (the API does not return it).
ESTIMATED_COST = Decimal("0.0400")
# Cloudflare overflow price of a 1024x1024 klein edit; the free allowance makes it 0 until used up.
CLOUDFLARE_ESTIMATED_COST = Decimal("0.0014")


class PromptRejected(Exception):
    """The provider's safety system refused the prompt/photo — retrying cannot help."""


class HttpImageProvider(ImageProvider):
    """Template method shared by the HTTP providers: send, classify the answer, decode."""

    #: Named in errors ("<name> unreachable", "<name> answered 500").
    service_name = "Image provider"

    def generate(
        self, prompt: str, source_image: bytes | None, references: Sequence[bytes] = ()
    ) -> GeneratedImage:
        try:
            resp = self._send(prompt, source_image, references)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise ExternalServiceError(f"{self.service_name} unreachable") from exc
        if self._is_refusal(resp):
            raise PromptRejected(resp.text[:200])
        if not self._is_success(resp):
            raise ExternalServiceError(f"{self.service_name} answered {resp.status_code}")
        return self._decode(resp)

    @abstractmethod
    def _send(
        self, prompt: str, source_image: bytes | None, references: Sequence[bytes]
    ) -> httpx.Response: ...

    @abstractmethod
    def _decode(self, resp: httpx.Response) -> GeneratedImage: ...

    def _is_refusal(self, resp: httpx.Response) -> bool:
        return _is_safety_refusal(resp.status_code, resp.text)

    def _is_success(self, resp: httpx.Response) -> bool:
        return resp.status_code == 200


def _is_safety_refusal(status: int, text: str) -> bool:
    lowered = text.lower()
    return status in (400, 422) and any(
        word in lowered for word in ("safety", "flagged", "moderat", "nsfw")
    )


class OpenAIImageProvider(HttpImageProvider):
    """Text-to-image (``/generations``) and photo-based edit (``/edits``)."""

    def __init__(self, api_key: str, model: str, timeout: float = 120.0) -> None:
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._model = model
        self._http = httpx.Client(timeout=timeout)

    def _send(
        self, prompt: str, source_image: bytes | None, references: Sequence[bytes]
    ) -> httpx.Response:
        if source_image is None:
            body = {"model": self._model, "prompt": prompt, "size": "1024x1024", "n": 1}
            return self._http.post(f"{IMAGES_URL}/generations", headers=self._headers, json=body)
        # Several inputs go as repeated ``image[]`` parts, the client's photo first.
        field = "image[]" if references else "image"
        files = [
            (field, (f"image{i}.png", data)) for i, data in enumerate([source_image, *references])
        ]
        # High input fidelity keeps the face and untouched details of the photo.
        form = {"model": self._model, "prompt": prompt, "n": "1", "input_fidelity": "high"}
        return self._http.post(f"{IMAGES_URL}/edits", headers=self._headers, data=form, files=files)

    def _is_refusal(self, resp: httpx.Response) -> bool:
        return resp.status_code == 400 and "safety" in resp.text.lower()

    def _decode(self, resp: httpx.Response) -> GeneratedImage:
        item = resp.json()["data"][0]
        if "b64_json" not in item:
            raise ExternalServiceError("Unexpected provider response")
        return GeneratedImage(base64.b64decode(item["b64_json"]), ESTIMATED_COST)


class CloudflareImageProvider(HttpImageProvider):
    """FLUX.2 [klein] 4B on Cloudflare Workers AI: text-to-image and photo edit in one model.

    The free allowance (10,000 neurons/day, account-wide) is roughly 80 edits at 1024x1024.
    The multipart field names (``prompt``, ``input_image_0``, ``width``, ``height``) follow
    Cloudflare's FLUX.2 models; verify them against the model's input schema when upgrading.
    """

    # Rides the free allowance, so ``AI_GLOBAL_DAILY_LIMIT`` caps it (and only it).
    free_tier = True

    def __init__(
        self, account_id: str, api_token: str, model: str, size: int, timeout: float = 120.0
    ) -> None:
        self._url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model}"
        self._headers = {"Authorization": f"Bearer {api_token}"}
        self._size = size
        self._http = httpx.Client(timeout=timeout)

    def _send(
        self, prompt: str, source_image: bytes | None, references: Sequence[bytes]
    ) -> httpx.Response:
        # Cloudflare takes multipart/form-data for these models; a file part is the photo.
        width, height = self._output_size(source_image)
        fields = {"prompt": prompt, "width": str(width), "height": str(height)}
        files: dict[str, tuple[str | None, object, str] | tuple[None, str]] = {
            k: (None, v) for k, v in fields.items()
        }
        if source_image is not None:
            for index, data in enumerate([source_image, *references]):
                files[f"input_image_{index}"] = (
                    f"image{index}.png",
                    data,
                    "application/octet-stream",
                )
        post = self._http.post
        return post(self._url, headers=self._headers, files=files)  # type: ignore[arg-type]

    def _output_size(self, source_image: bytes | None) -> tuple[int, int]:
        """The photo's own aspect ratio, so the result is not a squashed square."""
        photo_size = image_size(source_image) if source_image is not None else None
        if photo_size is None:
            return self._size, self._size
        return fit_size(*photo_size, self._size)

    def _decode(self, resp: httpx.Response) -> GeneratedImage:
        try:
            encoded = resp.json()["result"]["image"]
            return GeneratedImage(base64.b64decode(encoded), CLOUDFLARE_ESTIMATED_COST)
        except (KeyError, TypeError, ValueError) as exc:
            raise ExternalServiceError("Unexpected provider response") from exc


class LocalImageProvider(HttpImageProvider):
    """Self-hosted FLUX.2 [klein] 4B behind ``gpu_image_service`` (see that folder)."""

    service_name = "Local image service"

    def __init__(self, base_url: str, token: str, timeout: float = 180.0) -> None:
        self._url = base_url.rstrip("/") + "/generate"
        self._headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._http = httpx.Client(timeout=timeout)

    def _send(
        self, prompt: str, source_image: bytes | None, references: Sequence[bytes]
    ) -> httpx.Response:
        files: list[tuple[str, tuple[str | None, object] | tuple[str, bytes, str]]] = [
            ("prompt", (None, prompt))
        ]
        if source_image is not None:
            files.append(("image", ("source.png", source_image, "application/octet-stream")))
            files += [
                ("references", (f"reference{index}.png", data, "application/octet-stream"))
                for index, data in enumerate(references)
            ]
        post = self._http.post
        return post(self._url, headers=self._headers, files=files)  # type: ignore[arg-type]

    def _is_refusal(self, resp: httpx.Response) -> bool:
        return resp.status_code == 422 or super()._is_refusal(resp)

    def _is_success(self, resp: httpx.Response) -> bool:
        return resp.status_code == 200 and bool(resp.content)

    def _decode(self, resp: httpx.Response) -> GeneratedImage:
        return GeneratedImage(resp.content, Decimal("0"))


class FallbackProvider(ImageProvider):
    """Try providers in order; move on only when one is unavailable or out of quota.

    ``PromptRejected`` is final: another model would not make the prompt acceptable.
    """

    def __init__(self, providers: list[tuple[str, ImageProvider]]) -> None:
        self._providers = providers

    @property
    def has_non_free(self) -> bool:
        return any(not p.free_tier for _, p in self._providers)

    def generate(
        self,
        prompt: str,
        source_image: bytes | None,
        references: Sequence[bytes] = (),
        skip_free: bool = False,
    ) -> GeneratedImage:
        last: ExternalServiceError | None = None
        for name, provider in self._providers:
            if skip_free and provider.free_tier:
                continue
            try:
                return provider.generate(prompt, source_image, references)
            except ExternalServiceError as exc:
                log.warning("ai.provider_failed", provider=name, error=str(exc))
                last = exc
        raise last or ExternalServiceError("AI provider is not configured")


class UnconfiguredProvider(ImageProvider):
    def generate(
        self, prompt: str, source_image: bytes | None, references: Sequence[bytes] = ()
    ) -> GeneratedImage:
        raise ExternalServiceError("AI provider is not configured")


def build_provider() -> ImageProvider:
    """Pick providers from ``AI_PROVIDER``.

    ``auto`` chains every configured one: Cloudflare (free allowance), then the local GPU
    as its fallback, then OpenAI. A single name pins that provider.
    """
    available = _configured_providers()
    wanted = settings.ai_provider.lower()
    if wanted != "auto":
        return available.get(wanted) or UnconfiguredProvider()
    if not available:
        return UnconfiguredProvider()
    if len(available) == 1:
        return next(iter(available.values()))
    return FallbackProvider(list(available.items()))


def _configured_providers() -> dict[str, ImageProvider]:
    available: dict[str, ImageProvider] = {}
    if settings.cloudflare_account_id and settings.cloudflare_api_token:
        available["cloudflare"] = CloudflareImageProvider(
            settings.cloudflare_account_id,
            settings.cloudflare_api_token,
            settings.cloudflare_image_model,
            settings.cloudflare_image_size,
        )
    # A placeholder such as "..." in .env must not count as a configured service.
    if settings.local_image_url.startswith(("http://", "https://")):
        available["local"] = LocalImageProvider(
            settings.local_image_url, settings.local_image_token, settings.local_image_timeout
        )
    if settings.openai_api_key:
        available["openai"] = OpenAIImageProvider(settings.openai_api_key, settings.ai_image_model)
    return available
