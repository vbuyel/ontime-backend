"""The worker loop: relay -> e-mail queue -> scheduled jobs."""
from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from database import engine
from services.logging import get_logger

from .jobs import build_jobs
from .scheduler import Scheduler

log = get_logger(__name__)


class Worker:
    def __init__(self, services: dict[str, Any], scheduler: Scheduler | None = None) -> None:
        self._outbox = services["outbox"]
        self._notifications = services["notifications"]
        self.scheduler = scheduler or Scheduler(build_jobs(services), engine)

    def run_cycle(self) -> int:
        """One pass over every duty; returns how many items were handled.

        A failing step is logged and skipped: a database blip must not kill the process.
        """
        handled = 0
        for name, step in (
            ("outbox_relay", lambda: self._outbox.run_once().total),
            ("email_queue", lambda: self._notifications.deliver_pending().total),
            ("scheduler", lambda: len(self.scheduler.run_due())),
        ):
            try:
                handled += step()
            except Exception:
                log.exception("worker.step_failed", step=name)
        return handled

    def drain(self, max_passes: int = 50) -> None:
        """Process everything currently due, including work that other steps create
        (outbox -> queued e-mails). Scheduled jobs are not touched; used by tests and
        one-shot tooling.
        """
        for _ in range(max_passes):
            handled = self._outbox.drain().total
            handled += self._notifications.deliver_pending().total
            if handled == 0:
                return

    def run_forever(self, stop: threading.Event, poll_interval: float) -> None:
        log.info("worker.started", jobs=[job.name for job in self.scheduler.jobs])
        while not stop.is_set():
            handled = self.run_cycle()
            # Busy: go straight on. Idle: wait (and wake immediately on shutdown).
            if handled == 0:
                stop.wait(poll_interval)
        log.info("worker.stopped")


def make_pump(services: dict[str, Any]) -> Callable[[], None]:
    """A callable that delivers all due events and e-mails (for tests)."""
    worker = Worker(services)
    return worker.drain
