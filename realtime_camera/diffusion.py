"""Local realtime fallback — photorealistic live frame (no overlay)."""
from __future__ import annotations


def process_diffusion_frame(image, enriched_prompt: str = "", status: str = "waiting"):
    """Return the live camera frame unchanged. Generative edits come from Gemini."""
    _ = enriched_prompt, status
    return image
