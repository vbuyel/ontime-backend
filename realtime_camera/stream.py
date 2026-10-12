"""WebSocket /stream handler — frontend AI Camera contract."""
from __future__ import annotations

import asyncio
import time
from collections import Counter
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect, status

from realtime_camera.config import log
from realtime_camera.pipeline import process_inbound_frame
from realtime_camera.session import StreamSession
from services.exceptions import AuthenticationError

# Every connection spends paid Gemini calls: bound what one account can open and send.
MAX_STREAMS_PER_USER = 2
MAX_IMAGE_B64_CHARS = 2_000_000
MAX_PROMPT_CHARS = 500

_open_streams: Counter[str] = Counter()


def _extract_image(payload: dict[str, Any]) -> str:
    """Frontend sends ``image``; accept legacy ``frame`` as alias."""
    raw = payload.get("image")
    if raw is None:
        raw = payload.get("frame")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("missing 'image' (base64 JPEG string)")
    if len(raw) > MAX_IMAGE_B64_CHARS:
        raise ValueError("frame is too large")
    return raw


async def _authenticate(websocket: WebSocket) -> str | None:
    """User id from the ``ticket`` query parameter (``POST /api/v1/ai/camera-ticket``)."""
    ticket = websocket.query_params.get("ticket")
    if not ticket:
        return None
    auth = websocket.app.state.services["auth"]
    try:
        user = await asyncio.to_thread(auth.authenticate_camera, ticket)
    except AuthenticationError:
        return None
    return user.id if user.role == "customer" else None


async def safe_send(websocket: WebSocket, data: dict[str, Any]) -> None:
    try:
        await websocket.send_json(data)
    except Exception as exc:  # noqa: BLE001
        log.debug("ws.send_failed err=%s", exc)
        raise WebSocketDisconnect() from exc


async def handle_stream(websocket: WebSocket) -> None:
    """
    Bidirectional high-frequency frame loop.

    Connect with ``/stream?ticket=<camera ticket>``; without a valid ticket (or with
    too many streams already open for that customer) the handshake is refused.

    Client → server (~12 FPS)::
        { "image": "<base64 jpeg>", "prompt": "<optional style>" }

    Server → client::
        { "image": "<base64 jpeg>" }

    Overload policy: keep-latest — a concurrent reader always retains only the
    newest pending frame; older frames are dropped without closing the socket.
    """
    user_id = await _authenticate(websocket)
    if user_id is None or _open_streams[user_id] >= MAX_STREAMS_PER_USER:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    _open_streams[user_id] += 1
    try:
        await _serve(websocket)
    finally:
        _open_streams[user_id] -= 1
        if _open_streams[user_id] <= 0:
            del _open_streams[user_id]


async def _serve(websocket: WebSocket) -> None:
    await websocket.accept()
    session = StreamSession()
    peer = f"{websocket.client.host}:{websocket.client.port}" if websocket.client else "?"
    log.info("ws.connected peer=%s", peer)

    latest: dict[str, Any] | None = None
    frame_event = asyncio.Event()
    closed = asyncio.Event()

    async def reader() -> None:
        nonlocal latest
        try:
            while not closed.is_set():
                try:
                    payload = await websocket.receive_json()
                except WebSocketDisconnect:
                    closed.set()
                    frame_event.set()
                    return
                except Exception as exc:  # noqa: BLE001
                    log.warning("ws.bad_message peer=%s err=%s", peer, exc)
                    await safe_send(
                        websocket,
                        {"error": "expected JSON object with image+prompt"},
                    )
                    continue
                if not isinstance(payload, dict):
                    await safe_send(
                        websocket,
                        {"error": "expected JSON object with image+prompt"},
                    )
                    continue
                # Keep latest only — drop older unprocessed frames.
                latest = payload
                frame_event.set()
        except WebSocketDisconnect:
            closed.set()
            frame_event.set()

    async def worker() -> None:
        nonlocal latest
        while not closed.is_set():
            await frame_event.wait()
            if closed.is_set():
                return
            frame_event.clear()
            payload = latest
            latest = None
            if payload is None:
                continue

            t0 = time.perf_counter()
            try:
                image_b64 = _extract_image(payload)
                prompt = payload.get("prompt", session.user_prompt)
                if isinstance(prompt, str):
                    session.user_prompt = prompt[:MAX_PROMPT_CHARS]
                if not session.enriched_prompt:
                    session.enriched_prompt = session.user_prompt or "photorealistic"

                out_b64 = await process_inbound_frame(image_b64, session)
                latency_ms = (time.perf_counter() - t0) * 1000.0
                log.info(
                    "frame.ok peer=%s latency_ms=%.1f prompt=%r",
                    peer,
                    latency_ms,
                    (session.enriched_prompt or "")[:80],
                )
                # Contract for ontime-frontend AI Camera canvas.
                await safe_send(websocket, {"image": out_b64})
            except WebSocketDisconnect:
                closed.set()
                return
            except Exception as exc:  # noqa: BLE001
                latency_ms = (time.perf_counter() - t0) * 1000.0
                log.warning("frame.err peer=%s latency_ms=%.1f err=%s", peer, latency_ms, exc)
                # Keep socket alive; frontend can ignore error payloads. Only our own
                # validation messages go back — never internal exception text.
                message = str(exc) if isinstance(exc, ValueError) else "frame processing failed"
                try:
                    await safe_send(websocket, {"error": message})
                except WebSocketDisconnect:
                    closed.set()
                    return

            # If a newer frame arrived while we processed, loop immediately.
            if latest is not None:
                frame_event.set()

    reader_task = asyncio.create_task(reader())
    worker_task = asyncio.create_task(worker())
    try:
        await closed.wait()
    except Exception as exc:  # noqa: BLE001
        log.exception("ws.fatal peer=%s err=%s", peer, exc)
        try:
            await websocket.close(code=1011)
        except Exception:  # noqa: BLE001
            pass
    finally:
        closed.set()
        frame_event.set()
        for task in (reader_task, worker_task):
            task.cancel()
        await asyncio.gather(reader_task, worker_task, return_exceptions=True)
        for task in (session.gemini_task, session.image_edit_task):
            if task is not None and not task.done():
                task.cancel()
        log.info("ws.disconnected peer=%s", peer)
