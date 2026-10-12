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
# 5 was charge_platform_fees (the old T-5h fee). Do not reuse the lock id.
PROCESS_OVERDUE = 6
AI_GENERATIONS = 7
PURGE_TELEGRAM = 8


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
        Job("process_overdue", PROCESS_OVERDUE, timedelta(days=1), services["billing"].process_overdue),
        Job("ai_generations", AI_GENERATIONS, timedelta(seconds=10), services["ai"].process_queue),
        Job("purge_telegram", PURGE_TELEGRAM, timedelta(days=1), services["telegram"].purge),
    ]
