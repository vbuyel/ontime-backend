"""Base64 JPEG helpers. Prefer OpenCV when installed; otherwise passthrough-only utils."""
from __future__ import annotations

import base64
import re

_DATA_URL = re.compile(r"^data:image/[^;]+;base64,", re.IGNORECASE)


def strip_data_url(frame_b64: str) -> str:
    """Accept raw base64 or ``data:image/jpeg;base64,...`` — return bare base64."""
    s = frame_b64.strip()
    if s.startswith("data:"):
        return _DATA_URL.sub("", s, count=1)
    return s


def heavy_codecs_available() -> bool:
    try:
        import cv2  # noqa: F401
        import numpy  # noqa: F401
    except ImportError:
        return False
    return True


def decode_frame_b64(frame_b64: str):
    """Base64 JPEG → BGR uint8 ndarray. Requires opencv-python-headless + numpy."""
    import cv2
    import numpy as np

    raw_b64 = strip_data_url(frame_b64)
    try:
        raw = base64.b64decode(raw_b64, validate=False)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"invalid base64: {exc}") from exc
    buf = np.frombuffer(raw, dtype=np.uint8)
    bgr = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    if bgr is None:
        raise ValueError("JPEG decode failed")
    return bgr


def maybe_downscale(bgr, max_edge: int):
    """Cap long edge — diffusion + Gemini both benefit from smaller tensors."""
    import cv2

    h, w = bgr.shape[:2]
    edge = max(h, w)
    if edge <= max_edge:
        return bgr
    scale = max_edge / edge
    return cv2.resize(
        bgr,
        (int(w * scale), int(h * scale)),
        interpolation=cv2.INTER_AREA,
    )


def encode_frame_b64(bgr, quality: int) -> str:
    """BGR → compressed Base64 JPEG (no data-URL prefix)."""
    import base64 as b64
    import cv2

    ok, buf = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        raise ValueError("JPEG encode failed")
    return b64.b64encode(buf.tobytes()).decode("ascii")


def bgr_to_pil(bgr):
    """OpenCV BGR → PIL RGB (Gemini multimodal input)."""
    import cv2
    from PIL import Image

    return Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
