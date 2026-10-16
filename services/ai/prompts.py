"""Prompt wording: the model must change ONLY what the client asked for."""
from __future__ import annotations

from collections.abc import Sequence

from .elements import phrase_list

KEEP_THE_REST = (
    "Keep everything else exactly as in the original photo: the same person, face, "
    "expression, pose, clothing, background, lighting and framing."
)
REFERENCES_ONLY = (
    "The first image is the client's photo to edit. The other images are references "
    "only: copy from them just what is listed above, never the person, face or "
    "background."
)


def compose_prompt(
    prompt: str,
    has_photo: bool,
    takes: Sequence[Sequence[str]] = (),
    elements: Sequence[str] = (),
) -> str:
    """Wrap the client's words so the model changes ONLY what they asked for.

    Without a photo it is plain text-to-image, so the words go as they are. With a photo the
    model is told to keep every other detail of it unchanged; ``takes`` holds, per reference
    photo (image 2, 3, ...), the elements to copy from it and nothing more.
    """
    if not has_photo:
        return prompt
    changes = [prompt.strip()] if prompt.strip() else []
    for number, wanted in enumerate(takes, start=2):
        changes.append(f"from image {number} take only the {phrase_list(wanted)}")
    # Kept short on purpose: a long preservation list drowns the one change a small model
    # has to make, and it then hands back the photo nearly untouched.
    lines = [f"Edit the photo. Change ONLY this: {'; '.join(changes)}", KEEP_THE_REST]
    if elements:
        lines.insert(1, f"Only the {phrase_list(elements)} may change.")
    if takes:
        lines.append(REFERENCES_ONLY)
    return "\n\n".join(lines)


def guard_elements(
    prompt: str, elements: Sequence[str], takes: Sequence[Sequence[str]]
) -> list[str]:
    """The elements the whole request is about, or ``[]`` when that is not fully known.

    Free words alone say nothing about which part of the photo they touch; locking the photo
    to the reference elements would then undo whatever else the words asked for.
    """
    if prompt.strip() and not elements:
        return []
    merged = [*elements, *(item for wanted in takes for item in wanted)]
    return list(dict.fromkeys(merged))
