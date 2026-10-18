"""The scheduled jobs of the worker."""
from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

from services.registry import Services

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
FLAG_UNCONFIRMED = 9
CHECK_SLOT_WATCHES = 10


# (name, advisory-lock key, interval, the service method to run)
_SCHEDULE: tuple[tuple[str, int, timedelta, Callable[[Services], Callable[[], Any]]], ...] = (
    ("expire_held_bookings", EXPIRE_HELD, timedelta(minutes=1),
     lambda s: s.bookings.expire_stale_holds),
    ("send_reminders", SEND_REMINDERS, timedelta(minutes=5), lambda s: s.reminders.queue_reminders),
    ("cleanup_expired_tokens", CLEANUP_TOKENS, timedelta(days=1),
     lambda s: s.sessions.cleanup_expired_tokens),
    ("purge_outbox", PURGE_OUTBOX, timedelta(days=1), lambda s: s.outbox.purge),
    ("process_overdue", PROCESS_OVERDUE, timedelta(days=1), lambda s: s.overdue.process_overdue),
    ("ai_generations", AI_GENERATIONS, timedelta(seconds=10), lambda s: s.ai_worker.process_queue),
    ("purge_telegram", PURGE_TELEGRAM, timedelta(days=1), lambda s: s.telegram.purge),
    ("flag_unconfirmed_visits", FLAG_UNCONFIRMED, timedelta(minutes=15),
     lambda s: s.visit_watch.flag_unconfirmed),
    ("check_slot_watches", CHECK_SLOT_WATCHES, timedelta(minutes=5),
     lambda s: s.watch_notifier.check),
)


def build_jobs(services: Services) -> list[Job]:
    return [Job(name, key, every, pick(services)) for name, key, every, pick in _SCHEDULE]
