import threading
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.adapters.google_calendar import GoogleCalendar, GoogleConnector
from app.api.deps import current_user, get_analytics, vault
from app.domain import _freebusy
from app.domain.clock import MINSK
from app.domain.entities import Credential, Organization, Staff, StaffCalendar, User
from app.domain.errors import CalendarUnavailable, InvalidCredential
from app.domain.ports import CalendarEvent, Span
from app.domain.services.analytics import AnalyticsService
from app.main import app
from tests.conftest import Salon
from tests.fakes import FakeCalendar, Router

START = datetime(2030, 1, 15, tzinfo=MINSK)
END = START + timedelta(days=1)
DAY = START.date()
WORK = [(START + timedelta(hours=9), START + timedelta(hours=16))]


def team(n: int) -> list[Staff]:
    return [
        Staff(
            id=i,
            name=f"Member {i}",
            calendar=StaffCalendar(staff_id=i, hours_calendar_id=f"h{i}", google_calendar_id=f"b{i}"),
        )
        for i in range(1, n + 1)
    ]


class Calendar(FakeCalendar):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, list[str]]] = []
        self.broken: set[str] = set()
        self.revoked: set[str] = set()
        self.events_read: list[str] = []

    def busy(self, token: str, calendar_ids: list[str], start: datetime, end: datetime) -> dict[str, list[Span]]:
        assert 1 <= len(calendar_ids) <= 50
        assert (start, end) == (START, END)
        self.calls.append((token, calendar_ids))
        if token in self.revoked:
            raise InvalidCredential
        if self.broken.intersection(calendar_ids):
            raise CalendarUnavailable
        return {key: WORK if key.startswith("h") and token == "r" else [] for key in calendar_ids}

    def events_between(self, token: str, calendar_id: str, start: datetime, end: datetime) -> dict[str, CalendarEvent]:
        self.events_read.append(calendar_id)
        return {"ontime42": CalendarEvent("Booking", start, end), "other": CalendarEvent("Busy", start, end)}


@pytest.fixture
def calendar(salon: Salon) -> Calendar:
    adapter = Calendar()
    salon.sync.calendar = adapter
    return adapter


def test_plan_keeps_first_seen_order_and_complete_pairs() -> None:
    plan = _freebusy.FreeBusyPlan([(3, "a", "b"), (1, "b", "c"), (2, "c", "a")])
    assert plan.calendars == ["a", "b", "c"]
    assert plan.missing({"b"}) == [["a", "c"]]
    assert plan.hours({1}) == [["a", "c"]]
    assert plan.complete({"b", "a"}) == [(3, "a", "b")]
    assert plan.complete(set()) == []
    assert plan.missing(set(plan.calendars)) == []


@pytest.mark.parametrize(("size", "sizes"), [(0, []), (25, [50]), (26, [50, 2]), (51, [50, 50, 2])])
def test_report_batches_by_calendar(
    salon: Salon, org: Organization, calendar: Calendar, size: int, sizes: list[int]
) -> None:
    members = team(size) + [Staff(id=100, name="No calendar")]
    result = salon.sync.hours_and_busy(org.id, members, START, END)
    assert [len(keys) for _, keys in calendar.calls] == sizes
    assert result == {i: (WORK, []) for i in range(1, size + 1)}


def test_analytics_endpoint_counts_working_minutes_across_batches(
    client: TestClient, salon: Salon, org: Organization, calendar: Calendar, session: Session
) -> None:
    for i in range(25):
        session.add(
            Staff(
                organization_id=org.id,
                name=f"Member {i}",
                calendar=StaffCalendar(hours_calendar_id=f"h{i}", google_calendar_id=f"b{i}"),
            )
        )
    session.flush()
    app.dependency_overrides[current_user] = lambda: org.owner
    app.dependency_overrides[get_analytics] = lambda: AnalyticsService(session, salon.sync, lambda: START)
    response = client.get("/api/analytics")
    assert response.status_code == 200, response.text
    rows = response.json()["staff"]
    assert [len(keys) for _, keys in calendar.calls] == [50, 2]
    assert len(rows) == 26 and rows[0]["working_min"] == 0
    assert all(row["working_min"] == 420 for row in rows[1:])


def test_schedule_batches_hours_but_reads_individual_events(
    salon: Salon, org: Organization, calendar: Calendar
) -> None:
    hours, events = salon.sync.schedule(org.id, team(27), START, END, {27})
    assert calendar.calls == [("r", [f"h{i}" for i in range(1, 27)])]
    assert hours == {i: WORK for i in range(1, 27)}
    assert events == [(i, f"b{i}", "other", (START, END)) for i in range(1, 28)]


def test_schedule_isolates_bad_calendar_and_does_not_retry_singletons(
    salon: Salon, org: Organization, calendar: Calendar
) -> None:
    calendar.broken = {"h2", "h51"}
    hours, events = salon.sync.schedule(org.id, team(51), START, END, set())
    assert set(hours) == set(range(1, 51)) - {2}
    assert [row[0] for row in events] == sorted(hours)
    assert "b2" not in calendar.events_read
    assert len(calendar.calls) == 52
    with pytest.raises(CalendarUnavailable):
        salon.sync.hours_and_busy(org.id, team(2), START, END)


def test_failed_second_batch_does_not_publish_partial_cache(
    salon: Salon, org: Organization, calendar: Calendar
) -> None:
    staff = {org.id: team(27)}
    cache = {(org.id, "h1", DAY): WORK, (org.id, "b1", DAY): []}
    before = cache.copy()
    lock = threading.Lock()
    calendar.broken.add("b27")
    result, unavailable = salon.sync.cached_hours_and_busy_many(staff, DAY, cache, lock)
    assert unavailable and result == {org.id: {1: (WORK, [])}}
    assert [len(keys) for _, keys in calendar.calls] == [50, 2]
    assert cache == before
    calendar.broken.clear()
    result, unavailable = salon.sync.cached_hours_and_busy_many(staff, DAY, cache, lock)
    assert not unavailable and len(result[org.id]) == 27
    assert len(cache) == 54


def test_market_reads_only_missing_calendars_and_skips_credentials_on_full_hit(
    salon: Salon, org: Organization, calendar: Calendar, monkeypatch: pytest.MonkeyPatch
) -> None:
    staff = {org.id: team(26)}
    cache = {(org.id, "b1", DAY): []}
    lock = threading.Lock()
    expected = salon.sync.cached_hours_and_busy_many(staff, DAY, cache, lock)
    assert [len(keys) for _, keys in calendar.calls] == [50, 1]
    assert all("b1" not in keys for _, keys in calendar.calls)
    assert expected[0][org.id][26] == (WORK, [])
    monkeypatch.setattr(salon.sync.session, "scalars", lambda *args: pytest.fail("unexpected database read"))
    assert salon.sync.cached_hours_and_busy_many(staff, DAY, cache, lock) == expected
    assert len(calendar.calls) == 2


def test_same_calendar_ids_stay_separate_across_accounts(
    salon: Salon, org: Organization, session: Session, calendar: Calendar
) -> None:
    owner = User(email="owner@example.org", password_hash="x", first_name="A", last_name="B")
    other = Organization(owner=owner, name="Other", slug="other", unp="190000002")
    session.add(other)
    session.flush()
    session.add(
        Credential(
            organization_id=other.id, kind="google", external_id="other", secret=vault.seal({"refresh_token": "other"})
        )
    )
    session.flush()
    staff = {org.id: team(1), other.id: team(1)}
    cache = {}
    lock = threading.Lock()
    expected = {org.id: {1: (WORK, [])}, other.id: {1: ([], [])}}
    for _ in range(2):
        assert salon.sync.cached_hours_and_busy_many(staff, DAY, cache, lock) == (expected, False)
    assert len(calendar.calls) == 2
    assert len(cache) == 4
    calendar.revoked.add("other")
    calendar.broken.add("h1")
    assert salon.sync.cached_hours_and_busy_many(staff, DAY, {}, lock) == ({}, False)


@pytest.mark.parametrize(
    "response",
    [
        {},
        {"calendars": {}},
        {"calendars": {"hours": {}}},
        {"calendars": {"hours": {"busy": [{}]}}},
        {"calendars": {"hours": {"errors": [{"reason": "notFound"}], "busy": []}}},
    ],
)
def test_incomplete_remote_response_is_not_a_free_calendar(response: dict) -> None:
    router = Router({("POST", "/calendar/v3/freeBusy"): (200, response)})
    google = GoogleCalendar(GoogleConnector("id", "secret", "uri"), "https://x", "test", router)
    google.access["r"] = "access"
    with pytest.raises(CalendarUnavailable):
        google.busy("r", ["hours"], START, END)
