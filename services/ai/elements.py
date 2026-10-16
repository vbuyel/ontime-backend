"""What a client may ask to change on a photo: a closed list, so a request is never vague.

The same names are used by the API (``elements`` / a reference's ``take``), by the prompt
(``PHRASES``) and by the guard that restores the rest of the photo (``guard.REGIONS``).
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Literal, get_args

Element = Literal["hairstyle", "hair_color", "beard", "brows", "lashes", "makeup", "nails"]
ELEMENTS: tuple[str, ...] = get_args(Element)

# How an element is named to the image model.
PHRASES: dict[str, str] = {
    "hairstyle": "hairstyle (cut, length and shape of the hair)",
    "hair_color": "hair colour",
    "beard": "beard and moustache",
    "brows": "eyebrows",
    "lashes": "eyelashes",
    "makeup": "make-up",
    "nails": "nails (shape, length and colour)",
}


def phrase_list(elements: Sequence[str]) -> str:
    """``hair colour and nails`` / ``hair colour, nails and eyebrows``."""
    names = [PHRASES[e] for e in elements]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]
