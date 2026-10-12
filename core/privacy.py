"""Helpers that keep personal data and credentials out of logs and error columns."""
from __future__ import annotations

import hashlib
import hmac
import re

from core.config import settings

_EMAIL_RE = re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+")


def email_fingerprint(email: str) -> str:
    """Stable, non-reversible tag for correlating log lines about one address.

    Keyed HMAC (not a bare sha256): without ``SECRET_KEY`` an attacker cannot
    confirm a guessed address against a leaked log.
    """
    digest = hmac.new(
        settings.secret_key.encode("utf-8"),
        email.strip().lower().encode("utf-8"),
        hashlib.sha256,
    )
    return digest.hexdigest()[:16]


def scrub_emails(text: str) -> str:
    """Replace every e-mail address inside *text* (e.g. an SMTP error) by its fingerprint."""
    return _EMAIL_RE.sub(lambda m: f"<email:{email_fingerprint(m.group(0))}>", text)


# ``https://api.telegram.org/bot<id>:<secret>/method`` as it appears in httpx errors.
_BOT_TOKEN_RE = re.compile(r"bot\d{5,}:[\w\-]{20,}")


def scrub_secrets(text: str) -> str:
    """Remove credentials from *text* before it is stored or logged.

    Exception messages from HTTP clients embed the request URL, and Telegram puts the
    bot token in the URL path. Both the configured values and the token's shape are
    removed, so a rotated or mistyped token is covered as well.
    """
    for secret in (settings.telegram_bot_token, settings.telegram_webhook_secret):
        if secret:
            text = text.replace(secret, "<redacted>")
    return _BOT_TOKEN_RE.sub("bot<redacted>", text)
