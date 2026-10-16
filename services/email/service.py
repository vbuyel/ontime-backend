"""Email domain service."""
from __future__ import annotations

import html as html_lib
import re
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path

from core.privacy import email_fingerprint
from services.email.base import AbstractEmailService
from services.logging import get_logger

from .models import EmailMessage, EmailTemplate
from .ports import EmailSender

log = get_logger(__name__)

# Templates directory
TEMPLATE_DIR = Path(__file__).parent / "templates"

_BOOKING_PLACEHOLDERS = (
    "customer_name",
    "service_name",
    "personnel_name",
    "date",
    "time",
    "booking_id",
    "new_date",
    "new_time",
)
_PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")


def _render(template: str, values: Mapping[str, object], allowed: Iterable[str]) -> str:
    """Fill ``{name}`` placeholders, HTML-escaping every value.

    One pass over the template: a substituted value is never re-scanned, so user
    input cannot inject markup or smuggle in other placeholders. Placeholders that
    are not in *allowed* (e.g. CSS braces) are left untouched.
    """
    names = set(allowed)

    def substitute(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in names:
            return match.group(0)
        return html_lib.escape(str(values.get(name, "")), quote=True)

    return _PLACEHOLDER_RE.sub(substitute, template)

def _fill(template: str, values: Mapping[str, object]) -> str:
    """Plain substitution for links the server generated itself (never user input)."""
    for name, value in values.items():
        template = template.replace("{" + name + "}", str(value))
    return template


class EmailService(AbstractEmailService):
    def __init__(self, sender: EmailSender) -> None:
        self._sender = sender

    def send_booking_notification(
        self, to_email: str, booking_data: dict, template: EmailTemplate
    ) -> bool:
        html = _render(self._load_template(template), booking_data, _BOOKING_PLACEHOLDERS)
        subject = f"Booking Notification: {template.value.replace('_', ' ').title()}"
        message = EmailMessage(to_email=to_email, subject=subject, html_body=html)
        return self._deliver(message, "booking", template=template.value)

    def send_welcome_email(self, to_email: str, user_name: str) -> bool:
        values = {"user_name": user_name}
        html = _render(self._load_template(EmailTemplate.WELCOME), values, values)
        message = EmailMessage(to_email=to_email, subject="Welcome to OnTime!", html_body=html)
        return self._deliver(message, "welcome")

    def send_password_reset_email(
        self, to_email: str, reset_link: str, expiry_minutes: int = 15
    ) -> bool:
        values = {"reset_link": reset_link, "expiry_minutes": expiry_minutes}
        html = _fill(self._load_template(EmailTemplate.PASSWORD_RESET), values)
        subject = "Password Reset Request"
        return self._deliver(
            EmailMessage(to_email=to_email, subject=subject, html_body=html), "password_reset"
        )

    def send_invitation_email(
        self, to_email: str, accept_link: str, expiry_hours: int = 72
    ) -> bool:
        values = {"accept_link": accept_link, "expiry_hours": expiry_hours}
        html = _fill(self._load_template(EmailTemplate.INVITATION), values)
        subject = "You have been invited to OnTime"
        return self._deliver(
            EmailMessage(to_email=to_email, subject=subject, html_body=html), "invitation"
        )

    def send_email_change_email(
        self, to_email: str, confirm_link: str, expiry_hours: int = 24
    ) -> bool:
        values = {"confirm_link": confirm_link, "expiry_hours": expiry_hours}
        html = _render(self._load_template(EmailTemplate.EMAIL_CHANGE), values, values)
        subject = "Confirm your new e-mail address"
        return self._deliver(
            EmailMessage(to_email=to_email, subject=subject, html_body=html), "email_change"
        )

    def send_notice(self, to_email: str, subject: str, message: str) -> bool:
        values = {"subject": subject, "message": message}
        html = _render(self._load_template(EmailTemplate.NOTICE), values, values)
        return self._deliver(
            EmailMessage(to_email=to_email, subject=subject, html_body=html), "notice"
        )

    def send_templated(
        self, template: EmailTemplate, to_email: str, context: Mapping[str, object]
    ) -> bool:
        """Render and send a queued message (used by the notification worker)."""
        send = _TEMPLATED.get(template)
        if send is None:
            return self.send_booking_notification(to_email, dict(context), template)
        return send(self, to_email, context)

    def _load_template(self, template: EmailTemplate) -> str:
        template_path = TEMPLATE_DIR / f"{template.value}.html"
        try:
            with open(template_path, encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            return f"<html><body><h1>Fallback Template: {template.value}</h1></body></html>"

    def _deliver(self, message: EmailMessage, kind: str, **extra: str) -> bool:
        """Send and log the outcome (the recipient only as a fingerprint)."""
        fields = {"kind": kind, "recipient": email_fingerprint(message.to_email), **extra}
        sent = self._sender.send(message)
        if sent:
            log.info("email.sent", **fields)
        else:
            log.error("email.send_failed", **fields)
        return sent


def _number(context: Mapping[str, object], key: str, default: int) -> int:
    return int(str(context.get(key, default)))


# Queued template -> how its context becomes a message (booking templates are the default).
_TEMPLATED: dict[EmailTemplate, Callable[[EmailService, str, Mapping[str, object]], bool]] = {
    EmailTemplate.WELCOME: lambda svc, to, ctx: svc.send_welcome_email(
        to, str(ctx.get("user_name", ""))
    ),
    EmailTemplate.PASSWORD_RESET: lambda svc, to, ctx: svc.send_password_reset_email(
        to, str(ctx["reset_link"]), _number(ctx, "expiry_minutes", 15)
    ),
    EmailTemplate.INVITATION: lambda svc, to, ctx: svc.send_invitation_email(
        to, str(ctx["accept_link"]), _number(ctx, "expiry_hours", 72)
    ),
    EmailTemplate.EMAIL_CHANGE: lambda svc, to, ctx: svc.send_email_change_email(
        to, str(ctx["confirm_link"]), _number(ctx, "expiry_hours", 24)
    ),
    EmailTemplate.NOTICE: lambda svc, to, ctx: svc.send_notice(
        to, str(ctx.get("subject", "OnTime")), str(ctx.get("message", ""))
    ),
}
