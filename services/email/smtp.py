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
        self.from_email = os.environ.get("SMTP_FROM_EMAIL", "noreply@ontime.app")
        default_tls = "false" if self.port in (1025, 25) or self.host in ("mailpit", "localhost") else "true"
        self.use_tls = os.environ.get("SMTP_USE_TLS", default_tls).lower() in ("true", "1", "yes")
        self.use_ssl = os.environ.get("SMTP_USE_SSL", "false").lower() in ("true", "1", "yes") or self.port == 465
        self.timeout = int(os.environ.get("SMTP_TIMEOUT", "10"))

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
            
            if self.use_ssl:
                server_ctx = smtplib.SMTP_SSL(self.host, self.port, timeout=self.timeout)
            else:
                server_ctx = smtplib.SMTP(self.host, self.port, timeout=self.timeout)

            with server_ctx as server:
                if self.use_tls and not self.use_ssl:
                    server.starttls()
                if self.username and self.password:
                    server.login(self.username, self.password)
                server.send_message(msg)
                
            log.info("Email sent via SMTP", to_email=message.to_email, subject=message.subject)
            return True
        except Exception as e:
            log.error("Error sending email via SMTP", error=str(e), to_email=message.to_email)
            return False
