"""Content sniffing and EXIF removal (no image library: byte-level, JPEG and PNG)."""
from __future__ import annotations

import struct

from services.exceptions import ValidationError

ALLOWED_TYPES = {"image/jpeg", "image/png"}


def sniff_image_type(data: bytes) -> str | None:
    """The real type from the magic bytes — the client-supplied header/extension is ignored."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    return None


def _strip_jpeg(data: bytes) -> bytes:
    """Drop APP1 (EXIF / XMP) and APP13 (IPTC) segments."""
    out = bytearray(data[:2])  # SOI
    i = 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            raise ValidationError("Corrupt JPEG")
        marker = data[i + 1]
        if marker == 0xDA:  # start of scan: the rest is entropy-coded image data
            out += data[i:]
            return bytes(out)
        (length,) = struct.unpack(">H", data[i + 2 : i + 4])
        segment = data[i : i + 2 + length]
        if marker not in (0xE1, 0xED):
            out += segment
        i += 2 + length
    raise ValidationError("Corrupt JPEG")


def _strip_png(data: bytes) -> bytes:
    """Drop the eXIf / tEXt / iTXt / zTXt metadata chunks."""
    out = bytearray(data[:8])
    i = 8
    while i + 8 <= len(data):
        (length,) = struct.unpack(">I", data[i : i + 4])
        kind = data[i + 4 : i + 8]
        chunk = data[i : i + 12 + length]
        if kind not in (b"eXIf", b"tEXt", b"iTXt", b"zTXt"):
            out += chunk
        i += 12 + length
        if kind == b"IEND":
            return bytes(out)
    raise ValidationError("Corrupt PNG")


def strip_metadata(data: bytes, content_type: str) -> bytes:
    return _strip_jpeg(data) if content_type == "image/jpeg" else _strip_png(data)
