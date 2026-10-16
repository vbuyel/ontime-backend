"""Phone number normalisation to E.164."""
from __future__ import annotations

import re

import phonenumbers


def normalize_phone(raw: str) -> str:
    """Return *raw* in E.164 (``+380501234567``).

    Numbers must be international: either with a leading ``+`` or starting with the
    country code (``380501234567``). Raises ``ValueError`` when unparseable.
    """
    cleaned = re.sub(r"[\s().\-]", "", raw.strip())
    if not cleaned:
        raise ValueError("Phone number is required")
    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]
    elif not cleaned.startswith("+"):
        cleaned = "+" + cleaned
    try:
        parsed = phonenumbers.parse(cleaned, None)
    except phonenumbers.NumberParseException:
        raise ValueError("Invalid phone number") from None
    if not phonenumbers.is_possible_number(parsed):
        raise ValueError("Invalid phone number")
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
