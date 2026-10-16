"""Make a generated image match the client's photo: same format and the same pixel size.

Providers answer in their own format (Cloudflare: JPEG, OpenAI: PNG) and at a fixed or
requested resolution. The client expects the result to replace their photo one to one.
"""
from __future__ import annotations

import io

from PIL import Image, UnidentifiedImageError

from services.logging import get_logger

log = get_logger(__name__)

# A 10 MB upload can be huge; never inflate a result beyond this edge.
MAX_EDGE = 4096
_JPEG_QUALITY = 92


def image_size(data: bytes) -> tuple[int, int] | None:
    """Pixel size of a decodable image, or ``None``."""
    try:
        with Image.open(io.BytesIO(data)) as img:
            return img.size
    except (UnidentifiedImageError, OSError, ValueError):
        return None


def fit_size(width: int, height: int, long_edge: int) -> tuple[int, int]:
    """Size with the photo's aspect ratio for a model: multiples of 16, long edge <= ``long_edge``.

    Never above the photo's own size (no point asking a model to upscale), never below 256.
    """
    target = min(long_edge, max(width, height))
    scale = target / max(width, height)

    def snap(value: float) -> int:
        return max(256, int(round(value * scale / 16)) * 16)

    return snap(width), snap(height)


def conform_image(
    generated: bytes, *, content_type: str | None, size: tuple[int, int] | None
) -> bytes:
    """Re-encode ``generated`` as ``content_type`` at ``size`` (each skipped when unknown).

    A result that cannot be decoded is returned untouched: failing a paid generation over
    cosmetics would be worse than handing back what the provider produced.
    """
    if content_type not in ("image/jpeg", "image/png") and size is None:
        return generated
    try:
        with Image.open(io.BytesIO(generated)) as img:
            img.load()
            image = img.convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError):
        log.warning("ai.result_not_decodable")
        return generated
    if size is not None:
        image = _resized(image, size)
    return _encoded(image, content_type)


def _resized(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    """*size*, scaled down so the longer edge stays within ``MAX_EDGE``."""
    width, height = size
    edge = max(width, height)
    if edge > MAX_EDGE:
        scale = MAX_EDGE / edge
        width, height = round(width * scale), round(height * scale)
    if image.size == (width, height):
        return image
    return image.resize((width, height), Image.Resampling.LANCZOS)


def _encoded(image: Image.Image, content_type: str | None) -> bytes:
    out = io.BytesIO()
    if content_type == "image/png":
        image.save(out, format="PNG", optimize=True)
    else:
        image.save(out, format="JPEG", quality=_JPEG_QUALITY, optimize=True)
    return out.getvalue()
