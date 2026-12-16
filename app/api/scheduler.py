from collections.abc import Callable
from datetime import UTC, datetime

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy.orm import Session

from app.adapters.db import SessionLocal
from app.api.deps import bus, get_booking, get_orgs, get_waitlist, poll_user_calendars, registry, sync_calendars
from app.domain.clock import MINSK
from app.domain.events import Tick
from app.domain.services.workflows import WorkflowService

JOBS: dict[str, tuple[Callable[[Session], None], dict[str, int | str]]] = {
    "tick": (lambda _: bus.publish(Tick(datetime.now(UTC))), {"minute": "*"}),
    "expire_records": (lambda s: get_booking(s, sync_calendars(s), bus).expire(datetime.now(UTC)), {"minute": "*"}),
    "renew_watches": (lambda s: sync_calendars(s).renew_watches(datetime.now(UTC)), {"minute": 5}),
    "poll_user_calendars": (poll_user_calendars, {"minute": "*/5"}),
    "poll_calendars": (lambda s: sync_calendars(s).poll(), {"minute": "*/5"}),
    "retry_unp": (lambda s: get_orgs(s, registry).retry_unverified(), {"minute": 0}),
    "close_past_waitlist": (
        lambda s: get_waitlist(s).close_past(datetime.now(UTC).astimezone(MINSK).date()),
        {"hour": 0, "minute": 10},
    ),
    "purge_runs": (lambda s: WorkflowService(s).purge(datetime.now(UTC)), {"hour": 0, "minute": 10}),
}


def run(job: Callable[[Session], None]) -> None:
    with SessionLocal() as session:
        job(session)


def start() -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone=MINSK)
    for name, (job, cron) in JOBS.items():
        scheduler.add_job(run, "cron", args=[job], id=name, **cron)
    scheduler.start()
    return scheduler
