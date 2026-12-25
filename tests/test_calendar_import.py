from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.adapters.dev_google import DevGoogleConnector, DevPersonalCalendar
from app.api.deps import vault
from app.domain.entities import ExternalBusySlot, Organization, User
from app.domain.ports import CalendarEvent
from app.domain.scheduling import plan_calendar_import
from app.domain.services.personal_calendar import PersonalCalendarService

START = datetime(2030, 3, 10, 9, tzinfo=UTC)
END = START + timedelta(hours=1)
BUSY = CalendarEvent("Training", START, END)


@pytest.mark.parametrize("full", [False, True])
def test_import_plan(full: bool) -> None:
    zone = timezone(timedelta(hours=3))
    saved = [(key, START, END) for key in ("same", "moved", "gone", "empty", "reversed", "omitted")]
    changes = {
        "new": BUSY,
        "same": CalendarEvent("Renamed", START.astimezone(zone), END.astimezone(zone)),
        "moved": CalendarEvent("Training", START, END + timedelta(microseconds=1)),
        "gone": None,
        "empty": CalendarEvent("", START, START),
        "reversed": CalendarEvent("", END, START),
        "unknown": None,
    }
    plan = plan_calendar_import(changes, saved, full=full)
    assert plan.write == ["new", "moved"]
    assert sorted(plan.remove) == (["empty", "gone", "omitted", "reversed"] if full else ["empty", "gone", "reversed"])


@pytest.fixture
def calendar(session: Session) -> PersonalCalendarService:
    return PersonalCalendarService(session, DevGoogleConnector("http://testserver"), DevPersonalCalendar(), vault)


def test_partial_sync_and_empty_snapshot(calendar, session: Session, org: Organization, monkeypatch) -> None:
    owner = org.owner
    for key in ("keep", "move", "cancel", "invalid", "ontime42", "ontimep" + "a" * 48):
        calendar.calendar.put("user", "primary", key, BUSY)
    calendar.connect(owner, "user")
    slots = select(ExternalBusySlot.google_event_id, ExternalBusySlot.id, ExternalBusySlot.ends_at)
    before = {key: pk for key, pk, _ in session.execute(slots)}
    assert set(before) == {"keep", "move", "cancel", "invalid"}

    changes = {
        "move": CalendarEvent("", START, END + timedelta(hours=2)),
        "cancel": None,
        "invalid": CalendarEvent("", END, START),
        "ontime43": BUSY,
    }
    batches = iter([(changes, "next", False), ({}, "empty", False), ({}, "full", True)])
    monkeypatch.setattr(calendar.calendar, "personal_changes", lambda *_: next(batches))
    for token in ("next", "empty"):
        assert calendar.sync(owner).sync_token == token
        assert {key: (pk, end) for key, pk, end in session.execute(slots)} == {
            "keep": (before["keep"], END),
            "move": (before["move"], END + timedelta(hours=2)),
        }
    assert calendar.sync(owner).sync_token == "full"
    assert session.execute(slots).all() == []


def test_repeated_snapshot_skips_busy_writes(calendar, session: Session, org: Organization) -> None:
    calendar.calendar.put("user", "primary", "one", BUSY)
    calendar.connect(org.owner, "user")
    calendar.calendar.put("user", "primary", "one", CalendarEvent("Renamed", START, END))
    writes = []

    @event.listens_for(session.connection(), "before_cursor_execute")
    def capture(conn, cursor, statement, params, context, many):
        if "external_busy_slots" in statement and statement.startswith(("INSERT", "UPDATE", "DELETE")):
            writes.append(statement)

    calendar.sync(org.owner)
    assert writes == []


def test_full_import_is_scoped_to_one_user(calendar, session: Session, org: Organization) -> None:
    other = User(email="second@example.org", password_hash="x", first_name="A", last_name="B")
    session.add(Organization(owner=other, name="Second", slug="second", unp="190000002"))
    session.flush()
    for user in (other, org.owner):
        calendar.calendar.put(user.email, "primary", "shared", BUSY)
        calendar.connect(user, user.email)
    calendar.calendar.delete(org.owner.email, "primary", "shared")
    calendar.sync(org.owner)
    assert session.scalars(select(ExternalBusySlot.user_id)).all() == [other.id]
