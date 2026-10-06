"""Frame processing: Gemini image edit (slow) + photorealistic live fallback."""
from __future__ import annotations

import asyncio

import cv2

from realtime_camera.config import JPEG_QUALITY, MAX_FRAME_EDGE, log
from realtime_camera.frames import (
    decode_frame_b64,
    encode_frame_b64,
    heavy_codecs_available,
    maybe_downscale,
    strip_data_url,
)
from realtime_camera.gemini import image_edit_cooldown_remaining
from realtime_camera.session import StreamSession

_mode_logged = False


def pipeline_mode() -> str:
    return "styled" if heavy_codecs_available() else "passthrough"


def log_pipeline_mode_once() -> str:
    global _mode_logged
    mode = pipeline_mode()
    if not _mode_logged:
        _mode_logged = True
        if mode == "styled":
            log.info("pipeline.mode=styled backend=gemini-image (live fallback)")
        else:
            log.info(
                "pipeline.mode=passthrough "
                "(install: uv sync --group realtime-camera for styled frames)"
            )
    return mode


def _fit_to_live(ai_bgr, live_bgr):
    h, w = live_bgr.shape[:2]
    if ai_bgr.shape[0] == h and ai_bgr.shape[1] == w:
        return ai_bgr
    return cv2.resize(ai_bgr, (w, h), interpolation=cv2.INTER_LINEAR)


async def process_inbound_frame(image_b64: str, session: StreamSession) -> str:
    mode = log_pipeline_mode_once()
    bare = strip_data_url(image_b64)
    if not bare:
        raise ValueError("empty image payload")

    if mode == "passthrough":
        return bare

    from realtime_camera.diffusion import process_diffusion_frame
    from realtime_camera.gemini import maybe_schedule_gemini

    bgr = maybe_downscale(decode_frame_b64(bare), MAX_FRAME_EDGE)
    await maybe_schedule_gemini(session, bgr)

    prompt = session.enriched_prompt or session.user_prompt or "…"
    remaining = image_edit_cooldown_remaining()
    if remaining > 0 and not session.ai_status.startswith("quota"):
        session.ai_status = f"quota ~{max(1, int(remaining // 60))}m"

    if session.last_ai_bgr is not None:
        out = _fit_to_live(session.last_ai_bgr, bgr)
    else:
        out = await asyncio.to_thread(
            process_diffusion_frame,
            bgr,
            prompt,
            session.ai_status,
        )

    return encode_frame_b64(out, JPEG_QUALITY)
