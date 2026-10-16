"""Hard guard: nothing outside the requested part of the photo may change.

The prompt only *asks* the model to keep the rest of the photo. This module makes it a
guarantee for the parts it can locate: a face-parsing model (``gpu_image_service`` ``/parse``)
outlines where each element is on the client's photo and on the generated result, and every
pixel outside those regions is copied back from the original.

* hairstyle / hair colour: where hair is on the original or on the result (a new cut may
  cover the neck or uncover an ear, so both are allowed);
* beard: skin, lips and facial hair below the nose;
* brows, lashes, make-up: their own facial regions.

Nails (and anything else the parser cannot see) have no region: the result is then left as
the model drew it and the prompt alone constrains it.
"""
from __future__ import annotations

import io
from collections.abc import Sequence
from dataclasses import dataclass

import httpx
from PIL import Image, ImageChops, ImageDraw, ImageFilter, UnidentifiedImageError

from core.config import settings
from services.ai.ports import RegionParser
from services.exceptions import ExternalServiceError
from services.logging import get_logger

log = get_logger(__name__)

# The parser answers a single-channel image whose pixel value is an index into this tuple
# (CelebAMask-HQ classes). ``gpu_image_service/app.py`` keeps its own copy: keep them in step.
LABELS: tuple[str, ...] = (
    "background", "skin", "nose", "eye_g", "r_eye", "l_eye", "r_brow", "l_brow", "r_ear",
    "l_ear", "mouth", "u_lip", "l_lip", "hair", "hat", "ear_r", "neck_l", "neck", "cloth",
)

# The parser looks at a copy no larger than this: it works at 512 px anyway.
PARSE_EDGE = 768
# Less than this share of the photo means the parser found nothing to anchor on.
MIN_COVERAGE = 0.001


@dataclass(frozen=True)
class Region:
    labels: frozenset[str]
    below_nose: bool = False


REGIONS: dict[str, Region | None] = {
    "hairstyle": Region(frozenset({"hair"})),
    "hair_color": Region(frozenset({"hair"})),
    "beard": Region(
        frozenset({"skin", "mouth", "u_lip", "l_lip", "neck", "neck_l", "hair"}), below_nose=True
    ),
    "brows": Region(frozenset({"l_brow", "r_brow"})),
    "lashes": Region(frozenset({"l_eye", "r_eye"})),
    "makeup": Region(
        frozenset(
            {"skin", "nose", "l_eye", "r_eye", "l_brow", "r_brow", "mouth", "u_lip", "l_lip"}
        )
    ),
    "nails": None,  # hands are not parsed
}


class LocalRegionParser(RegionParser):
    """The ``/parse`` endpoint of the self-hosted ``gpu_image_service``."""

    def __init__(self, base_url: str, token: str, timeout: float = 60.0) -> None:
        self._url = base_url.rstrip("/") + "/parse"
        self._headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._http = httpx.Client(timeout=timeout)

    def parse(self, image: bytes) -> bytes:
        try:
            resp = self._http.post(
                self._url,
                headers=self._headers,
                files={"image": ("image.png", image, "application/octet-stream")},
            )
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise ExternalServiceError("Region parser unreachable") from exc
        if resp.status_code != 200 or not resp.content:
            raise ExternalServiceError(f"Region parser answered {resp.status_code}")
        return resp.content


def build_region_parser() -> RegionParser | None:
    """Available whenever the GPU service is configured (it hosts the parser)."""
    if settings.local_image_url.startswith(("http://", "https://")):
        return LocalRegionParser(settings.local_image_url, settings.local_image_token)
    return None


def _png(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def _decode(data: bytes) -> Image.Image | None:
    try:
        with Image.open(io.BytesIO(data)) as img:
            img.load()
            return img.convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError):
        return None


def _labels(raw: bytes, size: tuple[int, int]) -> Image.Image:
    try:
        with Image.open(io.BytesIO(raw)) as img:
            img.load()
            labels = img.convert("L")
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ExternalServiceError("Region parser returned an unreadable map") from exc
    if labels.size != size:
        labels = labels.resize(size, Image.Resampling.NEAREST)
    return labels


def _only(labels: Image.Image, names: frozenset[str]) -> Image.Image:
    ids = {LABELS.index(name) for name in names}
    return labels.point([255 if value in ids else 0 for value in range(256)])


def _allowed(maps: Sequence[Image.Image], regions: Sequence[Region]) -> Image.Image | None:
    """Union of the requested regions over the original and the result; ``None`` when empty."""
    size = maps[0].size
    total = Image.new("L", size, 0)
    for region in regions:
        part = Image.new("L", size, 0)
        for labels in maps:
            part = ImageChops.lighter(part, _only(labels, region.labels))
        if region.below_nose:
            # The nose is read from the original: the result may have been redrawn.
            nose = _only(maps[0], frozenset({"nose"})).getbbox()
            if nose is None:
                return None
            below = Image.new("L", size, 0)
            ImageDraw.Draw(below).rectangle((0, nose[3], size[0], size[1]), fill=255)
            part = ImageChops.darker(part, below)
        total = ImageChops.lighter(total, part)
    covered = sum(total.histogram()[128:])
    if covered / (size[0] * size[1]) < MIN_COVERAGE:
        return None
    return total


def _soften(mask: Image.Image) -> Image.Image:
    """Grow the region a little (edges of hair are fuzzy) and feather it."""
    grow = max(3, round(max(mask.size) * 0.02))
    wide = mask.filter(ImageFilter.GaussianBlur(grow)).point(lambda v: 255 if v > 16 else 0)
    return wide.filter(ImageFilter.GaussianBlur(max(1, grow // 3)))


def _label_maps(
    original: Image.Image, drawn: Image.Image, parser: RegionParser
) -> list[Image.Image]:
    """Face-parse both images at a reduced size (``PARSE_EDGE``)."""
    scale = min(1.0, PARSE_EDGE / max(original.size))
    small = (max(1, round(original.width * scale)), max(1, round(original.height * scale)))
    return [
        _labels(parser.parse(_png(image.resize(small, Image.Resampling.LANCZOS))), small)
        for image in (original, drawn)
    ]


def enforce(
    source: bytes, result: bytes, elements: Sequence[str], parser: RegionParser
) -> bytes | None:
    """The result with everything outside ``elements`` restored from the source.

    Returns PNG bytes at the source's size, or ``None`` when no guarantee can be given (an
    element without a region, an undecodable image, or nothing found to anchor on) — the
    caller then keeps the result as the model drew it.
    """
    regions = [REGIONS.get(element) for element in elements]
    if not regions or any(region is None for region in regions):
        return None
    original = _decode(source)
    drawn = _decode(result)
    if original is None or drawn is None:
        return None
    if drawn.size != original.size:
        drawn = drawn.resize(original.size, Image.Resampling.LANCZOS)

    maps = _label_maps(original, drawn, parser)
    mask = _allowed(maps, [r for r in regions if r is not None])
    if mask is None:
        log.info("ai.guard_no_region", elements=list(elements))
        return None
    mask = _soften(mask).resize(original.size, Image.Resampling.BILINEAR)
    return _png(Image.composite(drawn, original, mask))
