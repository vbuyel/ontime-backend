"""
Structured logging configuration.

Configures structlog with:
  - JSON output in production (APP_ENV=production)
  - Pretty colored output in development
  - Automatic correlation via request_id bound context
  - ISO-8601 timestamps

Usage:
    from services.logging import get_logger
    log = get_logger(__name__)
    log.info("booking.created", booking_id=str(bid), org_id=str(oid))
"""
from __future__ import annotations

import logging
import sys

import structlog

from core.config import settings
from core.privacy import scrub_secrets


class _ScrubSecretsFilter(logging.Filter):
    """Remove credentials from plain stdlib records (third-party libraries).

    structlog events travel as dicts and are left alone: they come from our own code,
    which never logs a secret.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = scrub_secrets(record.getMessage())
            record.args = None
        return True


def configure_logging() -> None:
    """Configure structlog. Call once at application startup."""
    is_production = settings.is_production

    shared_processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
    ]

    if is_production:
        renderer: structlog.types.Processor = structlog.processors.JSONRenderer()
    else:
        renderer = structlog.dev.ConsoleRenderer(colors=True)

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared_processors,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            renderer,
        ],
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)
    handler.addFilter(_ScrubSecretsFilter())

    root_logger = logging.getLogger()
    root_logger.handlers = [handler]
    root_logger.setLevel(logging.INFO)
    # httpx logs "HTTP Request: POST <url>" at INFO for every call, and the Telegram Bot
    # API carries the bot token in the URL path. Warnings and errors are still shown.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    """Return a bound structlog logger for the given module name."""
    return structlog.get_logger(name)
