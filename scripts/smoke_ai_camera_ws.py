#!/usr/bin/env python3
"""Smoke-test AI Camera WebSocket: send one JPEG, expect ``{ "image": ... }``.

Usage:
  # In-process (no server required):
  python scripts/smoke_ai_camera_ws.py

  # Against a running API (ticket from POST /api/v1/ai/camera-ticket as a customer):
  python scripts/smoke_ai_camera_ws.py --url ws://localhost:8000/stream --ticket <ticket>
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from urllib.parse import urlencode


def _tiny_jpeg_b64() -> str:
    """1×1-ish minimal JPEG as bare base64 (no Pillow required)."""
    raw = bytes(
        [
            0xFF,
            0xD8,
            0xFF,
            0xE0,
            0x00,
            0x10,
            0x4A,
            0x46,
            0x49,
            0x46,
            0x00,
            0x01,
            0x01,
            0x00,
            0x00,
            0x01,
            0x00,
            0x01,
            0x00,
            0x00,
            0xFF,
            0xDB,
            0x00,
            0x43,
            0x00,
            *([0x08] * 64),
            0xFF,
            0xC0,
            0x00,
            0x0B,
            0x08,
            0x00,
            0x01,
            0x00,
            0x01,
            0x01,
            0x01,
            0x11,
            0x00,
            0xFF,
            0xC4,
            0x00,
            0x14,
            0x00,
            0x01,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x03,
            0xFF,
            0xC4,
            0x00,
            0x14,
            0x10,
            0x01,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0xFF,
            0xDA,
            0x00,
            0x08,
            0x01,
            0x01,
            0x00,
            0x00,
            0x3F,
            0x00,
            0x7F,
            0xFF,
            0xD9,
        ]
    )
    return base64.b64encode(raw).decode("ascii")


def _ensure_env() -> None:
    os.environ.setdefault(
        "DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/on_time"
    )
    os.environ.setdefault("SECRET_KEY", "x" * 48)
    os.environ.setdefault("CORS_ORIGINS", "http://localhost:3000")
    os.environ.setdefault("RATE_LIMIT_ENABLED", "false")


def smoke_inprocess() -> None:
    _ensure_env()
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from main import app

    # The stream needs a camera ticket; in-process, accept any ticket as a customer.
    app.state.services["auth"].authenticate_camera = lambda _ticket: SimpleNamespace(
        id="smoke", role="customer"
    )

    client = TestClient(app)
    health = client.get("/camera/health")
    assert health.status_code == 200, health.text
    print("health:", health.json())

    with client.websocket_connect("/stream?ticket=smoke") as ws:
        ws.send_json({"image": _tiny_jpeg_b64(), "prompt": "cyberpunk"})
        msg = ws.receive_json()
        assert "image" in msg, msg
        assert isinstance(msg["image"], str) and len(msg["image"]) > 8, msg
        # data-URL input should also work
        ws.send_json(
            {
                "image": f"data:image/jpeg;base64,{_tiny_jpeg_b64()}",
                "prompt": "",
            }
        )
        msg2 = ws.receive_json()
        assert "image" in msg2, msg2
        print("ok: received image bytes≈", len(base64.b64decode(msg["image"])))


def smoke_live(url: str, ticket: str) -> None:
    try:
        from websockets.sync.client import connect
    except ImportError as exc:
        raise SystemExit(
            "Live mode needs websockets: pip install websockets\n"
            "Or run without --url for in-process TestClient smoke."
        ) from exc

    payload = json.dumps({"image": _tiny_jpeg_b64(), "prompt": "cyberpunk"})
    sep = "&" if "?" in url else "?"
    with connect(f"{url}{sep}{urlencode({'ticket': ticket})}") as ws:
        ws.send(payload)
        raw = ws.recv()
        msg = json.loads(raw)
        assert "image" in msg, msg
        print("ok:", url, "image bytes≈", len(base64.b64decode(msg["image"])))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--url",
        default="",
        help="Live WS URL (default: in-process TestClient against main:app)",
    )
    parser.add_argument("--ticket", default="", help="Camera ticket (required with --url)")
    args = parser.parse_args()
    if args.url:
        if not args.ticket:
            parser.error("--ticket is required with --url")
        smoke_live(args.url, args.ticket)
    else:
        smoke_inprocess()
    return 0


if __name__ == "__main__":
    sys.exit(main())
