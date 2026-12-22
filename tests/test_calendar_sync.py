import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event as sql_event
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.google_calendar import GoogleCalendar, GoogleConnector
from app.api.deps import get_bus
from app.config import settings
from app.domain.clock import MINSK
from app.domain.entities import Client, Organization, Record, StaffCalendar
from app.domain.events import CalendarConflict, EventBus, RecordCancelled, RecordChanged
from app.domain.ports import CalendarEvent
from app.domain.services.calendar_sync import as_event
from app.main import app
from tests.conftest import Salon
from tests.fakes import Router

START = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) + timedelta(days=5)


@pytest.fixture
def events(salon: Salon) -> list[object]:
    """What the calendar sync publishes, here and in the API."""
    published: list[object] = []
    salon.sync.bus = bus = EventBus()
    for event_type in (RecordChanged, RecordCancelled, CalendarConflict):
        bus.subscribe(event_type, published.append)
    app.dependency_overrides[get_bus] = lambda: bus
    return published


def make_record(session: Session, salon: Salon, start: datetime = START, phone: str = "+375291112233") -> Record:
    client = Client(organization_id=salon.master.organization_id, phone=phone, name="Анна")
    record = Record(
        staff=salon.master,
        service=salon.service,
        client=client,
        starts_at=start,
        ends_at=start + timedelta(hours=1),
        confirmed_at=datetime.now(UTC),
    )
    session.add(record)
    session.flush()
    salon.sync.write(record)
    salon.calendar.pending[salon.master.calendar.google_calendar_id] = {}
    return record


def test_every_master_gets_two_calendars_and_shares_both(owner: TestClient, session: Session, salon: Salon) -> None:
    staff_calendar = salon.master.calendar
    assert (staff_calendar.google_calendar_id, staff_calendar.hours_calendar_id) == ("cal-1", "cal-2")
    assert staff_calendar.watch_channel_id and staff_calendar.sync_token == "sync"

    added = owner.post("/api/staff", json={"name": "Мария"}).json()
    assert added["has_calendar"] is True
    assert len(session.scalars(select(StaffCalendar)).all()) == 2

    shared = owner.post(f"/api/staff/{added['id']}/share", json={"email": "maria@gmail.com"})
    assert shared.status_code == 204
    assert salon.calendar.shared == [("cal-3", "maria@gmail.com"), ("cal-4", "maria@gmail.com")]


def test_a_record_moved_or_deleted_in_google_follows(
    session: Session, org: Organization, salon: Salon, events: list[object]
) -> None:
    record = make_record(session, salon)
    later = as_event(record)
    later = CalendarEvent(later.title, START + timedelta(hours=2), START + timedelta(hours=3, minutes=30))
    salon.calendar.edit("cal-1", record.event_id, later)
    salon.sync.poll()
    assert (record.starts_at, record.ends_at) == (later.starts_at, later.ends_at)
    assert events == [RecordChanged(org.id, record.data())]

    salon.sync.poll()  # nothing new
    salon.calendar.edit("cal-1", record.event_id, None)
    salon.sync.poll()
    assert session.scalars(select(Record)).all() == []
    assert [type(event) for event in events] == [RecordChanged, RecordCancelled]


def test_a_move_onto_another_record_is_undone_in_google(
    session: Session, org: Organization, salon: Salon, events: list[object]
) -> None:
    first = make_record(session, salon)
    second = make_record(session, salon, START + timedelta(hours=2), "+375295556677")
    moved = CalendarEvent("Стрижка: Анна", START + timedelta(minutes=30), START + timedelta(hours=1, minutes=30))
    salon.calendar.edit("cal-1", second.event_id, moved)
    salon.sync.poll()

    assert second.starts_at == START + timedelta(hours=2)
    assert salon.records[second.event_id] == as_event(second)
    assert events == [CalendarConflict(org.id, moved, first.data())]


def test_an_own_event_over_a_record_warns_and_keeps_the_record(
    session: Session, org: Organization, salon: Salon, events: list[object]
) -> None:
    record = make_record(session, salon)
    personal = CalendarEvent("Личное", START - timedelta(minutes=30), START + timedelta(minutes=30))
    salon.calendar.edit("cal-1", "personal", personal)
    salon.calendar.edit("cal-1", "before", CalendarEvent("Утро", START - timedelta(hours=2), START))
    salon.sync.poll()
    assert events == [CalendarConflict(org.id, personal, record.data())]
    assert session.scalars(select(Record)).all() == [record]


def test_the_adapter_reads_changes_and_busy_time_and_writes_events_under_our_ids() -> None:
    items = [
        {
            "id": "ontime7",
            "status": "confirmed",
            "start": {"dateTime": "2030-01-15T12:00:00+03:00"},
            "end": {"dateTime": "2030-01-15T13:00:00+03:00"},
        },
        {
            "id": "day-off",
            "status": "confirmed",
            "summary": "Отпуск",
            "start": {"date": "2030-01-15"},
            "end": {"date": "2030-01-16"},
        },
        {
            "id": "free",
            "status": "confirmed",
            "transparency": "transparent",
            "start": {"date": "2030-01-15"},
            "end": {"date": "2030-01-16"},
        },
        {"id": "gone", "status": "cancelled"},
    ]
    busy = {"busy": [{"start": "2030-01-15T07:00:00Z", "end": "2030-01-15T16:00:00Z"}]}
    router = Router(
        {
            ("GET", "/calendar/v3/calendars/cal@1/events"): (200, {"items": items, "nextSyncToken": "next"}),
            ("POST", "/calendar/v3/freeBusy"): (200, {"calendars": {"hours@1": busy}}),
            ("POST", "/calendar/v3/calendars/cal@1/events"): (200, {"id": "ontime8"}),
        }
    )
    google = GoogleCalendar(GoogleConnector("id", "secret", "uri"), "https://x/api/webhooks/google", "t", router)
    google.access["r"] = "access"

    changed, token = google.changes("r", "cal@1", "previous")
    noon = datetime(2030, 1, 15, 12, tzinfo=MINSK)
    assert (token, router.requests[0].url.params["syncToken"]) == ("next", "previous")
    assert changed == {
        "ontime7": CalendarEvent("", noon, noon + timedelta(hours=1)),
        "day-off": CalendarEvent("Отпуск", datetime(2030, 1, 15, tzinfo=MINSK), datetime(2030, 1, 16, tzinfo=MINSK)),
        "free": None,
        "gone": None,
    }

    day = datetime(2030, 1, 15, tzinfo=MINSK)
    hours = google.busy("r", ["hours@1"], day, day + timedelta(days=1))
    assert hours == {"hours@1": [(datetime(2030, 1, 15, 7, tzinfo=UTC), datetime(2030, 1, 15, 16, tzinfo=UTC))]}

    google.put("r", "cal@1", "ontime8", CalendarEvent("Стрижка: Анна", noon, noon + timedelta(hours=1)))
    put, post = router.requests[-2:]
    assert (put.method, put.url.path, post.method) == ("PUT", "/calendar/v3/calendars/cal@1/events/ontime8", "POST")
    assert json.loads(post.content)["id"] == "ontime8"


def test_a_push_pulls_the_calendar(
    client: TestClient, session: Session, salon: Salon, events: list[object], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "google_webhook_secret", "push-secret")
    record = make_record(session, salon)

    def push(token: str = "push-secret") -> int:
        headers: dict[str, Any] = {
            "X-Goog-Channel-ID": salon.master.calendar.watch_channel_id,
            "X-Goog-Channel-Token": token,
            "X-Goog-Resource-State": "exists",
        }
        return client.post("/api/webhooks/google", headers=headers).status_code

    salon.calendar.edit("cal-1", record.event_id, None)
    assert push("forged") == 401
    assert events == []
    assert push() == 200
    assert [type(event) for event in events] == [RecordCancelled]


def test_personal_sync_rebuilds_an_expired_snapshot() -> None:
    requests = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        params = request.url.params
        if params.get("syncToken") == "expired":
            return httpx.Response(410)
        if params.get("pageToken") != "second":
            return httpx.Response(200, json={"items": [], "nextPageToken": "second"})
        return httpx.Response(
            200,
            json={
                "timeZone": "Europe/Warsaw",
                "items": [
                    {"id": "removed", "status": "cancelled"},
                    {
                        "id": "busy",
                        "status": "confirmed",
                        "start": {"date": "2030-01-15"},
                        "end": {"date": "2030-01-16"},
                    },
                ],
                "nextSyncToken": "fresh",
            },
        )

    google = GoogleCalendar(
        GoogleConnector("id", "secret", "uri"), "https://x/api/webhooks/google", "token", httpx.MockTransport(respond)
    )
    google.access["r"] = "access"
    events, token, full = google.personal_changes("r", "primary", "expired")
    assert full and token == "fresh" and events["removed"] is None
    assert events["busy"].starts_at == datetime(2030, 1, 14, 23, tzinfo=UTC)
    assert requests[0].url.params.get("timeMin") is None
    assert requests[1].url.params.get("timeMin") == requests[2].url.params.get("timeMin")
    assert requests[1].url.params.get("syncToken") is None


def test_personal_events_share_one_booking_query_and_keep_input_order(
    session: Session, org: Organization, salon: Salon, events: list[object]
) -> None:
    hour = timedelta(hours=1)
    first = make_record(session, salon)
    second = make_record(session, salon, START + 2 * hour, "+375295556677")
    later = CalendarEvent("Вторая", START + 2 * hour, START + 3 * hour)
    between = CalendarEvent("Перерыв", START + hour, START + 2 * hour)
    both = CalendarEvent("Две записи", START, START + 3 * hour)
    external = [later, between, both, later]
    for i, item in enumerate(external):
        salon.calendar.edit("cal-1", f"personal-{i}", item)
    reads = []

    def track_reads(conn, cursor, statement, params, context, many):
        if "FROM records" in statement:
            reads.append(statement)

    connection = session.connection()
    sql_event.listen(connection, "before_cursor_execute", track_reads)
    try:
        salon.sync.poll()
    finally:
        sql_event.remove(connection, "before_cursor_execute", track_reads)

    assert len(reads) == 1
    assert events == [
        CalendarConflict(org.id, later, second.data()),
        CalendarConflict(org.id, both, first.data()),
        CalendarConflict(org.id, both, second.data()),
        CalendarConflict(org.id, later, second.data()),
    ]


def test_events_on_opposite_sides_of_a_move_see_different_booking_times(
    session: Session, org: Organization, salon: Salon, events: list[object]
) -> None:
    record = make_record(session, salon)
    previous = record.data()
    before = CalendarEvent("Раньше", START, START + timedelta(hours=1))
    after = CalendarEvent("Позже", START + timedelta(hours=2), START + timedelta(hours=3))
    salon.calendar.edit("cal-1", "first", before)
    salon.calendar.edit("cal-1", record.event_id, after)
    salon.calendar.edit("cal-1", "second", before)
    salon.calendar.edit("cal-1", "third", after)
    salon.sync.poll()

    assert events == [
        CalendarConflict(org.id, before, previous),
        RecordChanged(org.id, record.data()),
        CalendarConflict(org.id, after, record.data()),
    ]


def test_cancelled_booking_is_absent_from_later_conflicts(
    session: Session, org: Organization, salon: Salon, events: list[object]
) -> None:
    record = make_record(session, salon)
    previous = record.data()
    personal = CalendarEvent("Личное", START, START + timedelta(hours=1))
    salon.calendar.edit("cal-1", "before", personal)
    salon.calendar.edit("cal-1", record.event_id, None)
    salon.calendar.edit("cal-1", "after", personal)
    salon.sync.poll()
    assert events == [CalendarConflict(org.id, personal, previous), RecordCancelled(org.id, previous)]


def test_zero_duration_event_keeps_strict_boundary_checks(
    session: Session, org: Organization, salon: Salon, events: list[object]
) -> None:
    record = make_record(session, salon)
    in_visit = START + timedelta(minutes=15)
    point = CalendarEvent("Отметка", in_visit, in_visit)
    salon.calendar.edit("cal-1", "boundary", CalendarEvent("Граница", START, START))
    salon.calendar.edit("cal-1", "point", point)
    salon.sync.poll()
    assert events == [CalendarConflict(org.id, point, record.data())]
