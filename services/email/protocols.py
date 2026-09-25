"""Email sending protocol (ISP / DIP)."""
from __future__ import annotations

from typing import Protocol, runtime_checkable

from .models import EmailMessage


@runtime_checkable
class EmailSender(Protocol):
    def send(self, message: EmailMessage) -> bool:
        """Send an email message. Returns True on success, False on failure."""
        ...
