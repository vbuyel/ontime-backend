"""Realtime camera routes — always registered on the main FastAPI app."""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, WebSocket
from fastapi.responses import JSONResponse

from realtime_camera.config import (
    GEMINI_IMAGE_MODEL,
    GEMINI_IMAGE_MODELS,
    GEMINI_MODEL,
    JPEG_QUALITY,
    log,
)
from realtime_camera.pipeline import log_pipeline_mode_once, pipeline_mode
from realtime_camera.stream import handle_stream


@asynccontextmanager
async def camera_lifespan(_app: FastAPI) -> AsyncIterator[None]:
    mode = log_pipeline_mode_once()
    log.info(
        "camera.startup mode=%s gemini_text=%s gemini_image=%s jpeg_q=%d",
        mode,
        GEMINI_MODEL,
        GEMINI_IMAGE_MODEL,
        JPEG_QUALITY,
    )
    if mode == "styled":
        try:
            from realtime_camera.gemini import get_genai_client

            get_genai_client()
        except Exception as exc:  # noqa: BLE001
            log.warning("camera.gemini_init_skipped err=%s", exc)
    yield
    log.info("camera.shutdown")


def register_realtime_camera(app: FastAPI) -> None:
    """Attach ``GET /camera/health`` and ``WS /stream`` (camera ticket required)."""

    @app.get("/camera/health")
    async def camera_health() -> JSONResponse:
        mode = pipeline_mode()
        gemini_ok = False
        if mode == "styled":
            try:
                from realtime_camera.gemini import get_genai_client

                gemini_ok = get_genai_client() is not None
            except Exception:  # noqa: BLE001
                gemini_ok = False
        return JSONResponse(
            {
                "status": "ok",
                "mode": mode,
                "backend": "gemini-image+opencv" if mode == "styled" else None,
                "gemini_configured": gemini_ok,
                "gemini_model": GEMINI_MODEL,
                "gemini_image_model": GEMINI_IMAGE_MODEL,
                "gemini_image_models": GEMINI_IMAGE_MODELS,
                "ws_url": "/stream",
            }
        )

    @app.websocket("/stream")
    async def stream_camera(websocket: WebSocket) -> None:
        await handle_stream(websocket)

    app.state.realtime_camera = True
    log.info("realtime_camera.registered paths=/camera/health,/stream")
