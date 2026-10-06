"""Per-connection mutable state for one WebSocket client."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any


@dataclass
class StreamSession:
    """Keeps Gemini off the hot path; caches the last AI-edited frame."""

    user_prompt: str = ""
    enriched_prompt: str = ""
    ai_status: str = "waiting"  # waiting | gemini_ok | quota … | gemini_failed
    last_gemini_at: float = 0.0
    last_image_edit_at: float = 0.0
    gemini_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    gemini_task: asyncio.Task[None] | None = None
    image_edit_task: asyncio.Task[None] | None = None
    # Last Gemini-edited BGR frame (real visual change). Shown until the next edit.
    last_ai_bgr: Any | None = None
    busy: bool = False
