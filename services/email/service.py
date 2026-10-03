"""Email domain service."""
from __future__ import annotations

import html as html_lib
import re
from collections.abc import Iterable, Mapping
from pathlib import Path

from core.privacy import email_fingerprint
from services.logging import get_logger

from .models import EmailMessage, EmailTemplate
from .protocols import EmailSender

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

class EmailService:
    def __init__(self, sender: EmailSender) -> None:
        self._sender = sender

    def _load_template(self, template: EmailTemplate) -> str:
        template_path = TEMPLATE_DIR / f"{template.value}.html"
        try:
            with open(template_path, encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            return f"<html><body><h1>Fallback Template: {template.value}</h1></body></html>"

    def send_booking_notification(self, to_email: str, booking_data: dict, template: EmailTemplate) -> bool:
        html = _render(self._load_template(template), booking_data, _BOOKING_PLACEHOLDERS)

        subject = f"Booking Notification: {template.value.replace('_', ' ').title()}"
        
        message = EmailMessage(
            to_email=to_email,
            subject=subject,
            html_body=html
        )
        
        success = self._sender.send(message)
        if success:
            log.info("email.sent", kind="booking", recipient=email_fingerprint(to_email), template=template.value)
        else:
            log.error("email.send_failed", kind="booking", recipient=email_fingerprint(to_email), template=template.value)
            
        return success

    def send_welcome_email(self, to_email: str, user_name: str) -> bool:
        html = self._load_template(EmailTemplate.WELCOME)
        html = _render(html, {"user_name": user_name}, ("user_name",))
        
        message = EmailMessage(
            to_email=to_email,
            subject="Welcome to On Time!",
            html_body=html
        )
        
        success = self._sender.send(message)
        if success:
            log.info("email.sent", kind="welcome", recipient=email_fingerprint(to_email))
        else:
            log.error("email.send_failed", kind="welcome", recipient=email_fingerprint(to_email))
            
        return success

    def send_password_reset_email(self, to_email: str, reset_link: str, expiry_minutes: int = 15) -> bool:
        html = self._load_template(EmailTemplate.PASSWORD_RESET)
        html = html.replace("{reset_link}", reset_link)
        html = html.replace("{expiry_minutes}", str(expiry_minutes))
        
        message = EmailMessage(
            to_email=to_email,
            subject="Password Reset Request",
            html_body=html
        )
        
        success = self._sender.send(message)
        if success:
            log.info("email.sent", kind="password_reset", recipient=email_fingerprint(to_email))
        else:
            log.error("email.send_failed", kind="password_reset", recipient=email_fingerprint(to_email))
            
        return success

    def send_invitation_email(self, to_email: str, accept_link: str, expiry_hours: int = 72) -> bool:
        html = self._load_template(EmailTemplate.INVITATION)
        html = html.replace("{accept_link}", accept_link)
        html = html.replace("{expiry_hours}", str(expiry_hours))

        message = EmailMessage(
            to_email=to_email,
            subject="You have been invited to On Time",
            html_body=html,
        )

        success = self._sender.send(message)
        if success:
            log.info("email.sent", kind="invitation", recipient=email_fingerprint(to_email))
        else:
            log.error("email.send_failed", kind="invitation", recipient=email_fingerprint(to_email))

        return success

    def send_email_change_email(
        self, to_email: str, confirm_link: str, expiry_hours: int = 24
    ) -> bool:
        html = _render(
            self._load_template(EmailTemplate.EMAIL_CHANGE),
            {"confirm_link": confirm_link, "expiry_hours": expiry_hours},
            ("confirm_link", "expiry_hours"),
        )
        message = EmailMessage(
            to_email=to_email, subject="Confirm your new e-mail address", html_body=html
        )
        success = self._sender.send(message)
        if success:
            log.info("email.sent", kind="email_change", recipient=email_fingerprint(to_email))
        else:
            log.error("email.send_failed", kind="email_change", recipient=email_fingerprint(to_email))
        return success

    def send_templated(self, template: EmailTemplate, to_email: str, context: Mapping[str, object]) -> bool:
        """Render and send a queued message (used by the notification worker)."""
        if template == EmailTemplate.WELCOME:
            return self.send_welcome_email(to_email, str(context.get("user_name", "")))
        if template == EmailTemplate.PASSWORD_RESET:
            return self.send_password_reset_email(
                to_email, str(context["reset_link"]), int(str(context.get("expiry_minutes", 15)))
            )
        if template == EmailTemplate.INVITATION:
            return self.send_invitation_email(
                to_email, str(context["accept_link"]), int(str(context.get("expiry_hours", 72)))
            )
        if template == EmailTemplate.EMAIL_CHANGE:
            return self.send_email_change_email(
                to_email, str(context["confirm_link"]), int(str(context.get("expiry_hours", 24)))
            )
        if template == EmailTemplate.NOTICE:
            return self.send_notice(
                to_email, str(context.get("subject", "On Time")), str(context.get("message", ""))
            )
        return self.send_booking_notification(to_email, dict(context), template)

    def send_notice(self, to_email: str, subject: str, message: str) -> bool:
        html = _render(
            self._load_template(EmailTemplate.NOTICE),
            {"subject": subject, "message": message},
            ("subject", "message"),
        )
        success = self._sender.send(EmailMessage(to_email=to_email, subject=subject, html_body=html))
        if success:
            log.info("email.sent", kind="notice", recipient=email_fingerprint(to_email))
        else:
            log.error("email.send_failed", kind="notice", recipient=email_fingerprint(to_email))
        return success
