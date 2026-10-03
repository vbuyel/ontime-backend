"""Minimal interval scheduler; every run is guarded by a cluster-wide advisory lock."""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import Engine

from services.logging import get_logger

from .locks import advisory_lock

log = get_logger(__name__)


@dataclass
class Job:
    """A periodic task. ``func`` MUST be idempotent: after a crash or lock hand-over a
    job may run slightly more often than ``interval``.
    """

    name: str
    job_id: int  # unique, stable: it is the advisory-lock key
    interval: timedelta
    func: Callable[[], object]
    next_run: float = field(default=0.0, repr=False)  # monotonic clock; 0 = run at once


class Scheduler:
    def __init__(
        self,
        jobs: list[Job],
        engine: Engine,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        ids = [job.job_id for job in jobs]
        if len(set(ids)) != len(ids):
            raise ValueError("Job ids must be unique (they are advisory-lock keys)")
        self.jobs = jobs
        self._engine = engine
        self._clock = clock

    def run_due(self) -> list[str]:
        """Run every job whose time has come; returns the names that actually ran."""
        ran: list[str] = []
        for job in self.jobs:
            now = self._clock()
            if now < job.next_run:
                continue
            job.next_run = now + job.interval.total_seconds()
            if self.run_job(job):
                ran.append(job.name)
        return ran

    def run_job(self, job: Job) -> bool:
        """Run *job* unless another worker holds its lock. Never raises."""
        try:
            with advisory_lock(self._engine, job.job_id) as acquired:
                if not acquired:
                    log.info("worker.job_skipped_locked", job=job.name)
                    return False
                job.func()
                return True
        except Exception:
            log.exception("worker.job_failed", job=job.name)
            return False
