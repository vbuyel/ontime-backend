"""Email domain models."""
from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel


class EmailTemplate(StrEnum):
    BOOKING_HELD = "booking_held"
    BOOKING_CONFIRMED = "booking_confirmed"
    BOOKING_CANCELLED = "booking_cancelled"
    BOOKING_RESCHEDULED = "booking_rescheduled"
    BOOKING_REMINDER = "booking_reminder"
    WELCOME = "welcome"
    PASSWORD_RESET = "password_reset"
    INVITATION = "invitation"
    EMAIL_CHANGE = "email_change"
    NOTICE = "notice"  # generic payment / billing message: {subject, message}


class EmailMessage(BaseModel):
    to_email: str
    subject: str
    html_body: str
    text_body: str | None = None
