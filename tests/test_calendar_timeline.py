from datetime import timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.routers import calendar
from app.domain.availability import GoogleBusy, Schedule, WorkingSpan
from app.domain.calendar_timeline import CalendarView
from app.domain.entities import CalendarEventEntry, CalendarShift, Organization, Record, User
from app.domain.services.platform_calendar import PlatformCalendar
from tests.test_platform_calendar import HOUR, PATH, START, booking, setup, times


def test_timeline_orders_mixed_events_by_instant_then_public_id() -> None:
    local = START.astimezone(timezone(timedelta(hours=3)))
    work = WorkingSpan(1, 4, (local, local + HOUR), 3)
    records = [
        Record(id=2, location_id=4, starts_at=START),
        Record(id=10, location_id=4, starts_at=START),
        Record(id=1, location_id=4, starts_at=START + timedelta(microseconds=1)),
    ]
    blocks = [CalendarShift(id=9, location_id=4, starts_at=START)]
    busy = GoogleBusy("google:2", work.span, None)
    meetings = [CalendarEventEntry(id=15, author_id=1, starts_at=START - HOUR)]
    view = CalendarView({4}, include_unassigned=False, types=None)
    plan = view.select(Schedule([work, work], blocks, records, (busy,)), meetings, None, True)
    assert plan.order == [
        ("org_event", 0),
        ("block", 0),
        ("booking", 1),
        ("booking", 0),
        ("google_busy", 0),
        ("shift", 0),
        ("shift", 1),
        ("booking", 2),
    ]


@pytest.mark.parametrize("unassigned", [False, True])
def test_location_scope_and_summary_are_independent_of_type_filter(unassigned: bool) -> None:
    sites = (1, 2, None)
    work = [WorkingSpan(3, site, (START, START + HOUR), i + 1) for i, site in enumerate(sites)]
    records = [Record(id=i + 1, starts_at=START, location_id=site) for i, site in enumerate(sites)]
    schedule = Schedule(work, [], records, ())
    view = CalendarView({1}, include_unassigned=unassigned, types=set())
    plan = view.select(schedule, [], None, True)
    assert plan.records == plan.work == ([0, 2] if unassigned else [0])
    assert plan.order == []


def test_google_visibility_and_calendar_metadata() -> None:
    scopes = [None, frozenset(), frozenset({2}), frozenset({1, 2})]
    busy = tuple(
        GoogleBusy(f"google:{i}", (START, START + HOUR), None, sites, calendar_id="private", user_id=4)
        for i, sites in enumerate(scopes)
    )
    schedule = Schedule([], [], [], busy)
    view = CalendarView({1}, include_unassigned=False, types={"google_busy"})
    assert view.select(schedule, [], None, True).order == [("google_busy", 0), ("google_busy", 3)]
    assert view.select(schedule, [], None, False).order == []
    assert calendar.busy_out(busy[0], 5).meta == {}
    assert calendar.busy_out(busy[0], 4).meta == {"google_calendar_id": "private"}


def test_staff_meetings_include_author_and_participant() -> None:
    participant = User(id=3)
    meetings = [
        CalendarEventEntry(id=1, starts_at=START, author_id=3),
        CalendarEventEntry(id=2, starts_at=START, author_id=4, participants=[participant]),
        CalendarEventEntry(id=3, starts_at=START, author_id=4),
    ]
    view = CalendarView({1}, include_unassigned=False, types={"org_event"})
    schedule = Schedule([], [], [], ())
    assert view.select(schedule, meetings, 3, False).order == []
    plan = view.select(schedule, meetings, 3, True)
    assert plan.order == [("org_event", 0), ("org_event", 1)]


def test_filtered_calendar_skips_meeting_query_and_unrequested_models(
    client: TestClient, session: Session, org: Organization, monkeypatch
) -> None:
    staff, service, branch, _ = setup(client, session, org)
    assert client.post(f"{PATH}/bookings", json=booking(staff, service, branch)).status_code == 201
    query = times(START, START + 8 * HOUR)
    original = client.get(PATH, params=query).json()

    def unexpected(*args, **kwargs):
        pytest.fail("The booking-only view should not load meetings or render shifts")

    monkeypatch.setattr(PlatformCalendar, "events", unexpected)
    monkeypatch.setattr(calendar, "work_out", unexpected)
    response = client.get(PATH, params=query | {"types": ["booking"]})
    assert response.status_code == 200
    assert response.json()["events"] == [e for e in original["events"] if e["type"] == "booking"]
    assert response.json()["summary"] == original["summary"]


def test_staff_without_a_linked_user_has_no_org_meetings(
    client: TestClient, session: Session, org: Organization
) -> None:
    staff, _, branch, _ = setup(client, session, org)
    body = {"location_id": branch.id, "title": "Meeting", **times(START, START + HOUR)}
    assert client.post(f"{PATH}/events", json=body).status_code == 201
    query = times(START, START + 8 * HOUR) | {"types": ["org_event"]}
    assert len(client.get(PATH, params=query).json()["events"]) == 1
    assert client.get(PATH, params=query | {"staff_id": staff.id}).json()["events"] == []
