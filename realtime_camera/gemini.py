"""Gemini: prompt enrichment + native image edit (slow path)."""
from __future__ import annotations

import asyncio
import io
import time

import numpy as np

from realtime_camera.config import (
    GEMINI_IMAGE_INTERVAL_S,
    GEMINI_IMAGE_MODEL,
    GEMINI_IMAGE_MODELS,
    GEMINI_INTERVAL_S,
    GEMINI_MAX_COOLDOWN_S,
    GEMINI_MODEL,
    GOOGLE_API_KEY,
    log,
)
from realtime_camera.frames import bgr_to_pil
from realtime_camera.session import StreamSession

_genai_client = None
_genai_failed = False
# Global cooldown after 429 so we don't burn the free tier every 4s.
_image_edit_cooldown_until = 0.0
# After a failed prompt enrichment, use the user's own prompt for a while instead of
# asking an overloaded model again every GEMINI_INTERVAL_S.
_enrich_cooldown_until = 0.0
ENRICH_COOLDOWN_TRANSIENT_S = 15.0
ENRICH_COOLDOWN_ERROR_S = 60.0

# "503 UNAVAILABLE ... high demand", gateway / deadline errors: worth a quick retry.
_TRANSIENT_MARKERS = ("503", "UNAVAILABLE", "500", "INTERNAL", "504", "DEADLINE_EXCEEDED")


def is_transient_error(exc: Exception) -> bool:
    text = str(exc)
    return any(marker in text for marker in _TRANSIENT_MARKERS)


async def _generate_with_retry(client, *, attempts: int = 3, **kwargs):
    """``generate_content`` with a short exponential backoff on transient Google errors."""
    for attempt in range(attempts):
        try:
            return await client.aio.models.generate_content(**kwargs)
        except Exception as exc:  # noqa: BLE001
            if attempt == attempts - 1 or not is_transient_error(exc):
                raise
            delay = 0.5 * (2**attempt)
            log.info("gemini.retry attempt=%d in=%.1fs err=%s", attempt + 1, delay, str(exc)[:80])
            await asyncio.sleep(delay)


def get_genai_client():
    global _genai_client, _genai_failed
    if _genai_failed:
        return None
    if _genai_client is not None:
        return _genai_client
    if not GOOGLE_API_KEY:
        log.warning("GOOGLE_API_KEY unset — Gemini disabled")
        _genai_failed = True
        return None
    try:
        from google import genai
    except ImportError:
        log.warning("google-genai not installed — Gemini disabled")
        _genai_failed = True
        return None
    _genai_client = genai.Client(api_key=GOOGLE_API_KEY)
    return _genai_client


def image_edit_cooldown_remaining() -> float:
    return max(0.0, _image_edit_cooldown_until - time.perf_counter())


def _set_image_cooldown(seconds: float, reason: str) -> None:
    global _image_edit_cooldown_until
    seconds = min(max(seconds, 0.0), GEMINI_MAX_COOLDOWN_S)
    _image_edit_cooldown_until = time.perf_counter() + seconds
    log.warning(
        "gemini.image_edit_cooldown_s=%.0f reason=%s",
        seconds,
        reason,
    )


async def enrich_prompt_with_gemini(image, user_prompt: str) -> str:
    global _enrich_cooldown_until
    client = get_genai_client()
    if client is None or not user_prompt.strip():
        return user_prompt.strip() or "photorealistic"
    if time.perf_counter() < _enrich_cooldown_until:
        return user_prompt.strip()

    instruction = (
        "You enrich real-time image-edit prompts. "
        "Look at the camera frame and the user's request. "
        "Reply with ONE short edit instruction (max 40 words). "
        "No quotes, no preamble, no markdown.\n\n"
        f"User request: {user_prompt.strip()}"
    )
    try:
        response = await _generate_with_retry(
            client, model=GEMINI_MODEL, contents=[instruction, image]
        )
        text = (response.text or "").strip().replace("\n", " ")
        return text[:400] if text else user_prompt.strip()
    except Exception as exc:  # noqa: BLE001
        cooldown = ENRICH_COOLDOWN_TRANSIENT_S if is_transient_error(exc) else ENRICH_COOLDOWN_ERROR_S
        _enrich_cooldown_until = time.perf_counter() + cooldown
        log.warning(
            "gemini.enrich_failed err=%s — using the plain prompt for %.0fs", str(exc)[:200], cooldown
        )
        return user_prompt.strip()


def _parse_retry_seconds(exc: Exception) -> float:
    """Extract RetryInfo delay from google-genai errors; default 15 minutes."""
    text = str(exc)
    # 'Please retry in 2h12m27s' / retryDelay': '7947s'
    import re

    m = re.search(r"retryDelay['\"]:\s*['\"](\d+(?:\.\d+)?)s", text)
    if m:
        return min(float(m.group(1)), 6 * 3600)
    m = re.search(r"retry in (\d+)h(\d+)m", text)
    if m:
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60
    if "429" in text or "RESOURCE_EXHAUSTED" in text:
        return 15 * 60
    if is_transient_error(exc):
        return 10.0  # "high demand" spikes pass quickly
    return 30.0


def _bgr_from_response(response) -> np.ndarray | None:
    """Extract first inline image from a generate_content response as BGR."""
    import cv2
    from PIL import Image

    parts = getattr(response, "parts", None) or []
    for part in parts:
        inline = getattr(part, "inline_data", None)
        if inline is None:
            continue
        data = getattr(inline, "data", None)
        if not data:
            continue
        if isinstance(data, str):
            import base64

            data = base64.b64decode(data)
        pil = Image.open(io.BytesIO(data)).convert("RGB")
        return cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)
    for part in parts:
        if hasattr(part, "as_image"):
            try:
                from PIL import Image as PILImage

                img = part.as_image()
                if isinstance(img, PILImage.Image):
                    return cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2BGR)
            except Exception:  # noqa: BLE001
                continue
    return None


async def edit_frame_with_gemini(image, edit_prompt: str) -> np.ndarray | None:
    """
    Ask a Gemini image model to rewrite the frame (beard, style, etc.).
    Tries ``GEMINI_IMAGE_MODELS`` in order (lite → standard → pro).
    """
    if image_edit_cooldown_remaining() > 0:
        return None

    client = get_genai_client()
    if client is None or not edit_prompt.strip():
        return None

    from google.genai import types

    instruction = (
        "Edit this camera selfie/photo according to the instruction. "
        "Keep the same person, pose, and framing. Apply the change clearly and photorealistically. "
        "Return only the edited image.\n\n"
        f"Instruction: {edit_prompt.strip()}"
    )
    models = GEMINI_IMAGE_MODELS or [GEMINI_IMAGE_MODEL]
    last_exc: Exception | None = None

    for model in models:
        try:
            response = await _generate_with_retry(
                client,
                attempts=2,
                model=model,
                contents=[instruction, image],
                config=types.GenerateContentConfig(
                    response_modalities=["TEXT", "IMAGE"],
                ),
            )
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            msg = str(exc)
            log.warning("gemini.image_edit_failed model=%s err=%s", model, msg[:200])
            # 404 → try next model; 429 → try next then cooldown if all fail
            if "404" in msg or "NOT_FOUND" in msg:
                continue
            if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
                continue
            continue

        try:
            bgr = _bgr_from_response(response)
        except Exception as exc:  # noqa: BLE001
            log.warning("gemini.image_parse_failed model=%s err=%s", model, exc)
            continue
        if bgr is not None:
            log.info("gemini.image_edit_model=%s", model)
            return bgr
        log.warning("gemini.image_edit_empty model=%s", model)

    if last_exc is not None:
        _set_image_cooldown(_parse_retry_seconds(last_exc), reason=str(last_exc)[:180])
    return None


async def maybe_schedule_gemini(session: StreamSession, bgr) -> None:
    """Throttled text enrichment + image edit. Never blocks the FPS path."""
    if get_genai_client() is None:
        return

    now = time.perf_counter()
    prompt = session.user_prompt.strip()
    if not prompt:
        return

    # --- text enrich (optional; failures are fine) ---
    if (
        now - session.last_gemini_at >= GEMINI_INTERVAL_S
        and (session.gemini_task is None or session.gemini_task.done())
    ):
        pil = bgr_to_pil(bgr.copy())
        session.last_gemini_at = now

        async def _enrich() -> None:
            async with session.gemini_lock:
                enriched = await enrich_prompt_with_gemini(pil, prompt)
                session.enriched_prompt = enriched
                log.info("gemini.enriched prompt=%r", enriched)

        session.gemini_task = asyncio.create_task(_enrich())

    # --- real image edit ---
    if image_edit_cooldown_remaining() > 0:
        return
    if (
        now - session.last_image_edit_at >= GEMINI_IMAGE_INTERVAL_S
        and (session.image_edit_task is None or session.image_edit_task.done())
    ):
        pil = bgr_to_pil(bgr.copy())
        edit_prompt = session.enriched_prompt or prompt
        session.last_image_edit_at = now

        async def _edit() -> None:
            t0 = time.perf_counter()
            edited = await edit_frame_with_gemini(pil, edit_prompt)
            ms = (time.perf_counter() - t0) * 1000.0
            if edited is not None:
                session.last_ai_bgr = edited
                session.ai_status = "gemini_ok"
                log.info(
                    "gemini.image_edit_ok latency_ms=%.0f shape=%sx%s prompt=%r",
                    ms,
                    edited.shape[1],
                    edited.shape[0],
                    edit_prompt[:80],
                )
            else:
                remaining = image_edit_cooldown_remaining()
                if remaining > 0:
                    session.ai_status = f"quota ~{int(remaining // 60)}m"
                else:
                    session.ai_status = "gemini_failed"
                log.warning("gemini.image_edit_ok=false latency_ms=%.0f", ms)

        session.image_edit_task = asyncio.create_task(_edit())
