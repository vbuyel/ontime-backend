"""SMTP email sender implementation."""
from __future__ import annotations

import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from services.logging import get_logger

from .models import EmailMessage

log = get_logger(__name__)

class SmtpEmailSender:
    def __init__(self) -> None:
        self.host = os.environ.get("SMTP_HOST", "localhost")
        self.port = int(os.environ.get("SMTP_PORT", "587"))
        self.username = os.environ.get("SMTP_USERNAME", "")
        self.password = os.environ.get("SMTP_PASSWORD", "")
        self.from_email = os.environ.get("SMTP_FROM_EMAIL", "noreply@marketview.app")
        self.use_tls = os.environ.get("SMTP_USE_TLS", "true").lower() in ("true", "1", "yes")

    def send(self, message: EmailMessage) -> bool:
        try:
            msg = MIMEMultipart("alternative")
            msg["Subject"] = message.subject
            msg["From"] = self.from_email
            msg["To"] = message.to_email
            
            if message.text_body:
                part1 = MIMEText(message.text_body, "plain")
                msg.attach(part1)
                
            part2 = MIMEText(message.html_body, "html")
            msg.attach(part2)
            
            with smtplib.SMTP(self.host, self.port) as server:
                if self.use_tls:
                    server.starttls()
                if self.username and self.password:
                    server.login(self.username, self.password)
                server.send_message(msg)
                
            log.info("Email sent via SMTP", to_email=message.to_email, subject=message.subject)
            return True
        except Exception as e:
            log.error("Error sending email via SMTP", error=str(e), to_email=message.to_email)
            return False
