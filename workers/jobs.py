"""The scheduled jobs of the worker."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from .scheduler import Job

# Stable advisory-lock keys. Never renumber an existing job.
EXPIRE_HELD = 1
SEND_REMINDERS = 2
CLEANUP_TOKENS = 3
PURGE_OUTBOX = 4
CHARGE_FEES = 5
PROCESS_OVERDUE = 6
AI_GENERATIONS = 7


def build_jobs(services: dict[str, Any]) -> list[Job]:
    return [
        Job(
            "expire_held_bookings",
            EXPIRE_HELD,
            timedelta(minutes=1),
            services["bookings"].expire_stale_holds,
        ),
        Job(
            "send_reminders",
            SEND_REMINDERS,
            timedelta(minutes=5),
            services["notifications"].queue_reminders,
        ),
        Job(
            "cleanup_expired_tokens",
            CLEANUP_TOKENS,
            timedelta(days=1),
            services["auth"].cleanup_expired_tokens,
        ),
        Job(
            "purge_outbox",
            PURGE_OUTBOX,
            timedelta(days=1),
            services["outbox"].purge,
        ),
        # The "T-5h" platform-fee rule (5.4): every minute, idempotent per booking.
        Job("charge_platform_fees", CHARGE_FEES, timedelta(minutes=1), services["payments"].charge_due_fees),
        Job("process_overdue", PROCESS_OVERDUE, timedelta(days=1), services["billing"].process_overdue),
        Job("ai_generations", AI_GENERATIONS, timedelta(seconds=10), services["ai"].process_queue),
    ]
