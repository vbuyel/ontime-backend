"""Phase 3: outbox relay, worker jobs, queued e-mail, reminders, health, hygiene."""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from card_confirm import confirm_saved_card
from fakes import BUSINESS_DETAILS

from services.notifications.records import QueuedMessageRecord
from services.registry import Services
from services.shared.events import DomainEvent, EventBus, EventDeliveryError
from services.shared.retry import RetryPolicy, exponential_backoff

DAY = "2030-01-07"


def at(hour: int, minute: int = 0) -> str:
    return f"{DAY}T{hour:02d}:{minute:02d}:00+00:00"


def start_dt(hour: int) -> datetime:
    return datetime(2030, 1, 7, hour, tzinfo=UTC)


def book(client, setup, start: str, headers=None):
    return client.post(
        "/api/v1/bookings",
        json={
            "customer_id": setup["customer"]["id"],
            "service_id": setup["service"]["id"],
            "personnel_id": setup["personnel"]["id"],
            "start": start,
            "payment_type": "on_site",
        },
        headers=headers,
    )


def services(client) -> Services:
    return client.app.state.services


def count(db_query, sql: str, **params) -> int:
    return db_query(sql, **params)[0][0]


class FlakyStore:
    """Wraps a store; ``add`` raises for the first *failures* calls."""

    def __init__(self, real, failures: int) -> None:
        self._real = real
        self.failures = failures

    def add(self, *args, **kwargs):
        if self.failures > 0:
            self.failures -= 1
            raise RuntimeError("calendar down")
        return self._real.add(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._real, name)


def make_outbox_due(db_execute) -> None:
    db_execute("UPDATE domain_outbox SET next_attempt_at = now() WHERE published_at IS NULL")


def make_emails_due(db_execute) -> None:
    db_execute("UPDATE notifications SET next_attempt_at = now() WHERE status = 'queued'")


# ======================================================================= 3.1
def test_backoff_grows_and_is_capped():
    delays = [exponential_backoff(n) for n in range(1, 12)]
    assert delays[0] == timedelta(seconds=10)
    assert delays[1] == timedelta(seconds=20)
    assert delays == sorted(delays)
    assert delays[-1] == timedelta(hours=1)
    assert exponential_backoff(10_000) == timedelta(hours=1)


def test_event_bus_runs_every_handler_then_reports_failures():
    bus = EventBus()
    seen: list[str] = []

    def bad(event):
        raise RuntimeError("boom")

    bus.subscribe("x", bad)
    bus.subscribe("x", lambda event: seen.append(event.name))
    event = DomainEvent("x", {}, datetime.now(UTC))
    with pytest.raises(EventDeliveryError) as info:
        bus.dispatch(event)
    assert seen == ["x"]  # the healthy handler still ran
    assert "boom" in str(info.value)


def test_booking_publishes_nothing_inline(client, booking_setup, db_query):
    """The request only writes the outbox; no handler has run yet."""
    assert book(client, booking_setup, at(10)).status_code == 201
    assert count(db_query, "SELECT count(*) FROM audit_log") == 0
    assert count(db_query, "SELECT count(*) FROM calendar_syncs") == 0
    assert count(db_query, "SELECT count(*) FROM notifications WHERE channel = 'internal'") == 0
    pending = db_query(
        "SELECT event_type FROM domain_outbox WHERE published_at IS NULL AND aggregate_type = 'booking'"
    )
    assert [row[0] for row in pending] == ["booking.held"]


def test_failing_handler_does_not_break_the_api_and_event_is_redelivered(
    client, booking_setup, db_query, db_execute, monkeypatch
):
    svc = services(client)
    flaky = FlakyStore(svc.integrations._store, failures=1)  # type: ignore[attr-defined]
    monkeypatch.setattr(svc.integrations, "_store", flaky)

    resp = book(client, booking_setup, at(10))
    assert resp.status_code == 201, resp.text  # was a 500 before the outbox relay

    first = svc.outbox.run_once()
    assert (first.done, first.retried) == (0, 1)
    row = db_query(
        "SELECT attempts, last_error, published_at, next_attempt_at > now() FROM domain_outbox "
        "WHERE event_type = 'booking.held'"
    )[0]
    assert row[0] == 1 and "calendar down" in row[1] and row[2] is None
    assert row[3] is True  # backed off, not retried immediately
    assert svc.outbox.run_once().total == 0  # nothing due while backing off

    make_outbox_due(db_execute)
    second = svc.outbox.run_once()
    assert (second.done, second.retried) == (1, 0)
    assert db_query("SELECT published_at FROM domain_outbox WHERE event_type = 'booking.held'")[0][0]

    # Handlers that succeeded on the first pass (audit, notifications) saw the event
    # twice but wrote once: idempotent by outbox id.
    assert count(db_query, "SELECT count(*) FROM calendar_syncs") == 1
    assert count(db_query, "SELECT count(*) FROM audit_log WHERE event = 'booking.held'") == 1
    assert count(db_query, "SELECT count(*) FROM notifications WHERE channel = 'internal'") == 1
    # E-mail goes to the client and to the organization's admin: each exactly once,
    # although the event was handled twice.
    recipients = [
        row[0]
        for row in db_query(
            "SELECT recipient FROM notifications "
            "WHERE channel = 'email' AND kind = 'booking.held' ORDER BY recipient"
        )
    ]
    assert recipients == sorted(
        [booking_setup["customer"]["email"], booking_setup["tenant"]["email"]]
    )


def test_event_is_dead_lettered_after_max_attempts(
    client, booking_setup, db_query, db_execute, monkeypatch
):
    svc = services(client)
    monkeypatch.setattr(svc.integrations, "_store", FlakyStore(svc.integrations._store, 99))  # type: ignore[attr-defined]
    monkeypatch.setattr(svc.outbox, "_max_attempts", 3)
    assert book(client, booking_setup, at(10)).status_code == 201

    results = []
    for _ in range(3):
        make_outbox_due(db_execute)
        results.append(svc.outbox.run_once())
    assert [r.retried for r in results] == [1, 1, 0]
    assert results[-1].dead == 1

    row = db_query(
        "SELECT attempts, dead_at IS NOT NULL, published_at FROM domain_outbox "
        "WHERE event_type = 'booking.held'"
    )[0]
    assert row[0] == 3 and row[1] is True and row[2] is None
    make_outbox_due(db_execute)
    assert svc.outbox.run_once().total == 0  # dead letters are left alone


def test_two_relays_never_deliver_the_same_event_twice(client, booking_setup, db_query):
    from database import SessionFactory, SqlOutboxRepository
    from services.outbox import OutboxRelay

    for hour in range(9, 14):
        assert book(client, booking_setup, at(hour)).status_code == 201
    assert count(db_query, "SELECT count(*) FROM domain_outbox WHERE published_at IS NULL") == 5

    delivered: list[str] = []
    lock = threading.Lock()

    def slow_handler(event: DomainEvent) -> None:
        time.sleep(0.3)  # long enough for the other relay to try the same rows
        with lock:
            delivered.append(event.id or "")

    def relay() -> OutboxRelay:
        bus = EventBus()
        bus.subscribe("booking.held", slow_handler)
        return OutboxRelay(SqlOutboxRepository(SessionFactory), bus, batch_size=3)

    barrier = threading.Barrier(2)

    def run(r: OutboxRelay):
        barrier.wait()
        return r.run_once()

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(run, [relay(), relay()]))

    assert sum(r.done for r in results) == 5
    assert len(delivered) == 5 and len(set(delivered)) == 5  # each exactly once
    assert count(db_query, "SELECT count(*) FROM domain_outbox WHERE published_at IS NULL") == 0


def test_registration_writes_user_registered_event(client, make_tenant, db_query):
    assert make_tenant()
    rows = db_query("SELECT event_type, published_at IS NOT NULL FROM domain_outbox")
    assert ("user.registered", True) in [tuple(r) for r in rows]


def test_outbox_retention_purges_old_delivered_events_only(client, booking_setup, db_execute, db_query):
    svc = services(client)
    assert book(client, booking_setup, at(10)).status_code == 201
    assert book(client, booking_setup, at(11)).status_code == 201
    svc.outbox.run_once()
    db_execute(
        "UPDATE domain_outbox SET published_at = now() - interval '31 days' "
        "WHERE id = (SELECT id FROM domain_outbox WHERE aggregate_type = 'booking' LIMIT 1)"
    )
    # An old but still undelivered event must never be purged.
    assert book(client, booking_setup, at(12)).status_code == 201
    db_execute(
        "UPDATE domain_outbox SET occurred_at = now() - interval '90 days' WHERE published_at IS NULL"
    )

    before = count(db_query, "SELECT count(*) FROM domain_outbox")
    assert svc.outbox.purge() == 1
    assert count(db_query, "SELECT count(*) FROM domain_outbox") == before - 1
    assert count(db_query, "SELECT count(*) FROM domain_outbox WHERE published_at IS NULL") == 1


# ======================================================================= 3.2
def test_expire_held_job_expires_stale_holds_once(
    client, booking_setup, expire_hold, db_query
):
    svc = services(client)
    stale = book(client, booking_setup, at(10)).json()
    fresh = book(client, booking_setup, at(12)).json()
    expire_hold(stale["id"])

    assert svc.bookings.expire_stale_holds() == 1
    assert svc.bookings.expire_stale_holds() == 0  # idempotent

    cancelled = client.get(f"/api/v1/bookings/{stale['id']}").json()
    assert cancelled["status"] == "cancelled"
    assert cancelled["cancellation_reason"] == "confirmation_timeout"
    assert client.get(f"/api/v1/bookings/{fresh['id']}").json()["status"] == "held"
    assert (
        count(
            db_query,
            "SELECT count(*) FROM domain_outbox WHERE event_type = 'booking.cancelled' AND aggregate_id = :id",
            id=stale["id"],
        )
        == 1
    )
    # The slot is free again.
    assert book(client, booking_setup, at(10)).status_code == 201


def test_scheduled_job_runs_once_when_two_workers_race(client):
    from database import engine
    from workers.scheduler import Job, Scheduler

    runs: list[int] = []

    def job_body() -> None:
        runs.append(1)
        time.sleep(0.6)

    job = Job("slow", 901, timedelta(minutes=1), job_body)
    scheduler_a = Scheduler([job], engine)
    scheduler_b = Scheduler([Job("slow", 901, timedelta(minutes=1), job_body)], engine)
    barrier = threading.Barrier(2)

    def run(scheduler: Scheduler) -> bool:
        barrier.wait()
        return scheduler.run_job(scheduler.jobs[0])

    with ThreadPoolExecutor(2) as pool:
        outcomes = list(pool.map(run, [scheduler_a, scheduler_b]))

    assert sorted(outcomes) == [False, True]
    assert len(runs) == 1
    # The lock is released afterwards: the job can run again.
    assert scheduler_a.run_job(scheduler_a.jobs[0]) is True


def test_scheduler_runs_jobs_on_interval_and_survives_failures(client):
    from database import engine
    from workers.scheduler import Job, Scheduler

    now = [1000.0]
    calls = {"ok": 0, "bad": 0}

    def ok() -> None:
        calls["ok"] += 1

    def bad() -> None:
        calls["bad"] += 1
        raise RuntimeError("boom")

    scheduler = Scheduler(
        [
            Job("ok", 902, timedelta(seconds=60), ok),
            Job("bad", 903, timedelta(seconds=60), bad),
        ],
        engine,
        clock=lambda: now[0],
    )
    assert scheduler.run_due() == ["ok"]  # both started, only "ok" succeeded
    assert scheduler.run_due() == []  # not due yet
    now[0] += 61
    assert scheduler.run_due() == ["ok"]
    assert calls == {"ok": 2, "bad": 2}

    with pytest.raises(ValueError):
        Scheduler([Job("a", 1, timedelta(1), ok), Job("b", 1, timedelta(1), ok)], engine)


def test_worker_job_set_covers_the_planned_tasks(client):
    from workers.jobs import build_jobs

    jobs = {job.name: job for job in build_jobs(services(client))}
    assert jobs["expire_held_bookings"].interval == timedelta(minutes=1)
    assert jobs["send_reminders"].interval == timedelta(minutes=5)
    assert jobs["cleanup_expired_tokens"].interval == timedelta(days=1)
    assert len({job.job_id for job in jobs.values()}) == len(jobs)


# ======================================================================= 3.3
def test_unreachable_smtp_does_not_touch_the_request_and_mail_goes_out_later(
    client, email_sender, db_query, db_execute, run_worker
):
    email_sender.pump = None  # we drive the worker by hand in this test
    email_sender.fail = True

    resp = client.post(
        "/api/v1/auth/register/business",
        json={
            **BUSINESS_DETAILS,
            "organization_name": "Slow SMTP Inc",
            "timezone": "UTC",
            "email": "owner@example.com",
            "password": "CorrectHorse123!",
        },
    )
    assert resp.status_code == 201
    assert email_sender.attempts == 0  # the request never talked to SMTP

    run_worker()  # relay queues the welcome mail, worker tries and fails
    assert email_sender.attempts == 1
    row = db_query("SELECT status, attempts, last_error FROM notifications WHERE channel = 'email'")[0]
    assert row[0] == "queued" and row[1] == 1 and row[2]
    assert "owner@example.com" not in row[2]
    assert email_sender._sent == []

    run_worker()  # backing off: not retried yet
    assert email_sender.attempts == 1

    email_sender.fail = False  # SMTP is back
    make_emails_due(db_execute)
    run_worker()
    assert [m.to_email for m in email_sender._sent] == ["owner@example.com"]
    row = db_query(
        "SELECT status, payload IS NULL, sent_at IS NOT NULL FROM notifications WHERE channel = 'email'"
    )[0]
    assert tuple(row) == ("sent", True, True)


def test_email_fails_permanently_after_max_attempts(
    client, email_sender, db_query, db_execute, monkeypatch
):
    email_sender.pump = None
    email_sender.fail = True
    monkeypatch.setattr(services(client).notification_dispatcher, "_max_attempts", 2)
    resp = client.post("/api/v1/auth/register/business", json={
        **BUSINESS_DETAILS,
        "organization_name": "Dead Mail", "timezone": "UTC",
        "email": "dead@example.com", "password": "CorrectHorse123!",
    })
    assert resp.status_code == 201

    svc = services(client)
    svc.outbox.drain()
    for _ in range(3):
        make_emails_due(db_execute)
        svc.notification_dispatcher.deliver_pending()
    row = db_query("SELECT status, attempts, payload IS NULL FROM notifications WHERE channel = 'email'")[0]
    assert tuple(row) == ("failed", 2, True)
    assert email_sender.attempts == 2  # not retried after it failed


def test_forgot_password_is_queued_with_a_one_time_link_scrubbed_after_sending(
    client, email_sender, make_tenant, db_query
):
    tenant = make_tenant()
    email_sender.pump = None
    baseline = email_sender.attempts
    resp = client.post("/api/v1/auth/forgot-password", json={"email": tenant["email"]})
    assert resp.status_code == 202
    queued = db_query(
        "SELECT status, payload->>'reset_link' FROM notifications WHERE kind = 'auth.password_reset'"
    )[0]
    assert queued[0] == "queued" and "reset-password?token=" in queued[1]
    assert email_sender.attempts == baseline  # the request itself sent nothing

    services(client).notification_dispatcher.deliver_pending()
    sent = db_query(
        "SELECT status, payload IS NULL FROM notifications WHERE kind = 'auth.password_reset'"
    )[0]
    assert tuple(sent) == ("sent", True)  # the link no longer sits in the table
    assert "reset-password?token=" in email_sender._sent[-1].html_body


def test_two_workers_never_send_the_same_email(client, email_sender):
    from database import SessionFactory, SqlNotificationRepository

    email_sender.pump = None
    svc = services(client)
    for i in range(4):
        svc.message_queue.password_reset(f"user{i}@example.com", f"https://x/{i}", 60)

    repo = SqlNotificationRepository(SessionFactory)
    sent: list[str] = []
    lock = threading.Lock()

    def slow_send(row: QueuedMessageRecord) -> None:
        time.sleep(0.3)
        with lock:
            sent.append(str(row.recipient))

    barrier = threading.Barrier(2)

    def run(_):
        barrier.wait()
        return repo.dispatch_queued(slow_send, RetryPolicy(limit=2, max_attempts=3))

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(run, range(2)))
    assert sum(r.done for r in results) == 4
    assert sorted(sent) == [f"user{i}@example.com" for i in range(4)]


# ======================================================================= 3.4
def test_reminders_for_confirmed_bookings_only_and_only_once(
    client, booking_setup, email_sender, db_query, run_worker
):
    svc = services(client)
    notifications = svc.reminders
    confirmed = book(client, booking_setup, at(10)).json()
    held = book(client, booking_setup, at(12)).json()
    confirm_saved_card(client, confirmed["id"])
    run_worker()

    start = start_dt(10)

    # 25h before: too early for any reminder.
    assert notifications.queue_reminders(now=start - timedelta(hours=25)) == 0
    # 23h50m before: the 24h reminder is due.
    assert notifications.queue_reminders(now=start - timedelta(hours=23, minutes=50)) == 1
    # Re-scans (every 5 minutes) must not queue it again.
    assert notifications.queue_reminders(now=start - timedelta(hours=23, minutes=45)) == 0
    # Decision A.6: there is no 2h reminder.
    assert notifications.queue_reminders(now=start - timedelta(hours=1, minutes=55)) == 0

    run_worker()
    reminders = [m for m in email_sender.sent_messages if "Reminder" in m.subject]
    assert len(reminders) == 1
    kinds = db_query("SELECT kind FROM notifications WHERE kind LIKE 'booking.reminder.%' ORDER BY kind")
    assert [k[0] for k in kinds] == ["booking.reminder.24h"]
    # The held (unconfirmed) booking at 12:00 never got one.
    assert count(
        db_query, "SELECT count(*) FROM notifications WHERE booking_id = :id AND kind LIKE 'booking.reminder.%'",
        id=held["id"],
    ) == 0


def test_no_stale_reminder_for_a_booking_made_at_the_last_minute(client, booking_setup):
    notifications = services(client).reminders
    booking = book(client, booking_setup, at(10)).json()
    confirm_saved_card(client, booking["id"])
    # Only 3h before the start: the 24h moment is long gone.
    assert notifications.queue_reminders(now=start_dt(10) - timedelta(hours=3)) == 0


def test_rescheduled_booking_is_reminded_for_its_new_time(client, booking_setup):
    notifications = services(client).reminders
    booking = book(client, booking_setup, at(10)).json()
    confirm_saved_card(client, booking["id"])
    assert notifications.queue_reminders(now=start_dt(10) - timedelta(hours=23, minutes=50)) == 1

    moved = client.post(f"/api/v1/bookings/{booking['id']}/reschedule", params={"start": at(14)})
    assert moved.status_code == 200, moved.text
    assert notifications.queue_reminders(now=start_dt(14) - timedelta(hours=23, minutes=50)) == 1


def test_cancelled_booking_gets_no_reminder(client, booking_setup):
    notifications = services(client).reminders
    booking = book(client, booking_setup, at(10)).json()
    confirm_saved_card(client, booking["id"])
    client.post(f"/api/v1/bookings/{booking['id']}/cancel")
    assert notifications.queue_reminders(now=start_dt(10) - timedelta(hours=23, minutes=50)) == 0


# ======================================================================= 3.5
def test_health_live_and_ready(client):
    assert client.get("/api/v1/health/live").json()["status"] == "ok"
    assert client.get("/api/v1/health").status_code == 200
    ready = client.get("/api/v1/health/ready")
    assert ready.status_code == 200 and ready.json()["status"] == "ok"


def test_ready_is_503_when_database_is_down_but_live_stays_200(client, monkeypatch):
    import api.v1.health as health

    def broken_session():
        raise ConnectionError("database is down")

    monkeypatch.setattr(health, "SessionFactory", broken_session)
    ready = client.get("/api/v1/health/ready")
    assert ready.status_code == 503
    assert ready.json()["status"] == "unavailable"
    assert "database is down" not in ready.text  # no internals leaked
    assert client.get("/api/v1/health/live").status_code == 200


def test_ready_is_503_when_database_hangs(client, monkeypatch):
    import api.v1.health as health

    monkeypatch.setattr(health, "READINESS_TIMEOUT_SECONDS", 0.2)
    monkeypatch.setattr(health, "_check_database", lambda: time.sleep(1.0))
    started = time.monotonic()
    assert client.get("/api/v1/health/ready").status_code == 503
    assert time.monotonic() - started < 0.9


# ======================================================================= 3.6
def test_email_fingerprint_is_keyed_and_stable():
    from core.privacy import email_fingerprint, scrub_emails

    assert email_fingerprint("Ann@Example.com") == email_fingerprint("ann@example.com ")
    assert email_fingerprint("ann@example.com") != email_fingerprint("bob@example.com")
    assert "ann@example.com" not in scrub_emails("550 <ann@example.com>: rejected")


def test_logs_never_contain_email_addresses(client, email_sender, make_tenant, caplog):
    address = "pii-check@example.com"
    caplog.set_level("INFO")
    tenant = make_tenant(email=address)
    client.post("/api/v1/auth/forgot-password", json={"email": address})
    client.post("/api/v1/auth/login", json={"email": address, "password": tenant["password"]})
    assert email_sender.sent_messages  # the mails really went through the logged code paths
    assert address not in caplog.text


def test_cleanup_expired_tokens_keeps_live_and_unexpired_revoked_tokens(
    client, make_tenant, db_execute, db_query
):
    tenant = make_tenant()
    user_id = tenant["user"]["id"]
    for name, expires, revoked in (
        ("expired", "now() - interval '2 days'", "true"),
        ("expired-recent", "now() - interval '1 hour'", "false"),
        ("revoked-but-valid", "now() + interval '3 days'", "true"),
        ("live", "now() + interval '3 days'", "false"),
    ):
        db_execute(
            "INSERT INTO refresh_tokens (id, user_id, token_hash, expires_at, revoked) "
            f"VALUES (gen_random_uuid(), :u, :h, {expires}, {revoked})",
            u=user_id,
            h=name,
        )
    for name, expires, used in (
        ("r-expired", "now() - interval '2 days'", "false"),
        ("r-used", "now() + interval '1 hour'", "true"),
        ("r-live", "now() + interval '1 hour'", "false"),
    ):
        db_execute(
            "INSERT INTO password_reset_tokens (id, user_id, token_hash, expires_at, used) "
            f"VALUES (gen_random_uuid(), :u, :h, {expires}, {used})",
            u=user_id,
            h=name,
        )

    assert services(client).sessions.cleanup_expired_tokens() == 3
    kept_refresh = {
        r[0]
        for r in db_query(
            "SELECT token_hash FROM refresh_tokens "
            "WHERE token_hash IN ('expired','expired-recent','revoked-but-valid','live')"
        )
    }
    assert kept_refresh == {"expired-recent", "revoked-but-valid", "live"}
    kept_reset = {r[0] for r in db_query("SELECT token_hash FROM password_reset_tokens WHERE token_hash LIKE 'r-%'")}
    assert kept_reset == {"r-live"}
    # A token that is still valid keeps working after the sweep (the login's own token).
    refresh = client.post("/api/v1/auth/refresh", json={"refresh_token": tenant["tokens"]["refresh_token"]})
    assert refresh.status_code == 200
