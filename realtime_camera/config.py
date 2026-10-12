"""Runtime knobs for latency vs quality. All values come from the environment."""
from __future__ import annotations

import logging
import os

# Text / prompt enrichment
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.7-flash")

# Image edit models (Nano Banana family). Free-tier image output is currently
# "Not available" (limit 0) on Gemini API — billing required. Prefer the cheapest
# lite model first, then fall back to fuller image models.
# See: https://ai.google.dev/gemini-api/docs/models
_DEFAULT_IMAGE_MODELS = (
    "gemini-3.1-flash-lite-image,"  # Nano Banana 2 Lite — cheapest / best first try
    "gemini-3.1-flash-image,"  # Nano Banana 2
    "gemini-nano-banana-2.1,"  # Nano Banana 2.1
    "gemini-3-pro-image"  # Nano Banana Pro — quality, costlier
)
GEMINI_IMAGE_MODEL = os.getenv("GEMINI_IMAGE_MODEL", "gemini-3.1-flash-lite-image")
GEMINI_IMAGE_MODELS = [
    m.strip()
    for m in os.getenv("GEMINI_IMAGE_MODELS", _DEFAULT_IMAGE_MODELS).split(",")
    if m.strip()
]
# Ensure primary is first in the try-list.
if GEMINI_IMAGE_MODEL not in GEMINI_IMAGE_MODELS:
    GEMINI_IMAGE_MODELS.insert(0, GEMINI_IMAGE_MODEL)
else:
    GEMINI_IMAGE_MODELS = [GEMINI_IMAGE_MODEL] + [
        m for m in GEMINI_IMAGE_MODELS if m != GEMINI_IMAGE_MODEL
    ]

# Google may answer a 429 with a retry delay of hours. Never stay locked out that long:
# once billing / quota is fixed the camera should recover within minutes, not after a restart.
GEMINI_MAX_COOLDOWN_S = float(os.getenv("GEMINI_MAX_COOLDOWN_S", "600"))
GEMINI_INTERVAL_S = float(os.getenv("GEMINI_INTERVAL_S", "3.0"))
GEMINI_IMAGE_INTERVAL_S = float(os.getenv("GEMINI_IMAGE_INTERVAL_S", "4.0"))
JPEG_QUALITY = int(os.getenv("STREAM_JPEG_QUALITY", "75"))
MAX_FRAME_EDGE = int(os.getenv("STREAM_MAX_EDGE", "512"))
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
)
log = logging.getLogger("realtime_camera")
