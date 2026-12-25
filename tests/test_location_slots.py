from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.domain.entities import (
    CalendarShift,
    Client,
    ExternalBusySlot,
    Location,
    Organization,
    Record,
    Service,
    Staff,
    User,
    UserGoogleCredential,
    manager_locations,
    staff_locations,
)
from app.domain.ports import CalendarEvent
from app.domain.services.booking import BookingService
from app.main import app
from tests.conftest import Salon

START = datetime(2035, 6, 12, 8, tzinfo=UTC)
HOUR = timedelta(hours=1)
PATH = "/api/calendar/slots"


def assign(session: Session, member: Staff, site: Location) -> None:
    session.execute(staff_locations.insert().values(staff_id=member.id, location_id=site.id))


def shift(session: Session, member: Staff, site: Location, start: datetime, hours: int, kind: str = "shift") -> None:
    session.add(
        CalendarShift(staff_id=member.id, location_id=site.id, starts_at=start, ends_at=start + hours * HOUR, kind=kind)
    )


def test_one_snapshot_for_ten_locations(client: TestClient, session: Session, org: Organization, salon: Salon) -> None:
    app.dependency_overrides[current_user] = lambda: org.owner
    sites = [Location(organization_id=org.id, name=str(i)) for i in range(10)]
    session.add_all(sites)
    session.flush()
    assign(session, salon.master, sites[-1])
    salon.work(START, START + 2 * HOUR)
    salon.records["other"] = CalendarEvent("Занято", START, START + HOUR)
    with (
        patch.object(BookingService, "schedule", autospec=True, side_effect=BookingService.schedule) as load,
        patch.object(salon.calendar, "busy", wraps=salon.calendar.busy) as read_hours,
        patch.object(salon.calendar, "events_between", wraps=salon.calendar.events_between) as read_events,
    ):
        result = client.get(PATH, params={"service_id": salon.service.id, "day": str(START.date())})
    assert result.status_code == 200, result.text
    assert [(row["location_id"], datetime.fromisoformat(row["starts_at"])) for row in result.json()] == [
        (sites[-1].id, START + HOUR)
    ]
    assert (load.call_count, read_hours.call_count, read_events.call_count) == (1, 1, 1)


def test_combined_search_matches_individual_sites_and_restricts_managers(
    client: TestClient, session: Session, org: Organization
) -> None:
    app.dependency_overrides[current_user] = lambda: org.owner
    service = Service(organization_id=org.id, title="Стрижка", price=30, duration_min=60)
    anna, boris = [Staff(organization_id=org.id, name=n, services=[service]) for n in ("A", "B")]
    east, west, remote = [
        Location(organization_id=org.id, name=z, timezone=z) for z in ("Europe/Minsk", "America/New_York", "Asia/Tokyo")
    ]
    manager = User(
        email="manager@example.org",
        first_name="A",
        last_name="B",
        role="manager",
        password_hash="x",
        member_organization_id=org.id,
    )
    session.add_all([anna, boris, east, west, remote, manager])
    session.flush()
    for person, site in ((anna, east), (anna, west), (boris, east), (boris, remote)):
        assign(session, person, site)
    shift(session, anna, east, START - 12 * HOUR + timedelta(minutes=7), 3)
    shift(session, anna, west, START + 19 * HOUR, 3)
    shift(session, boris, east, START, 4)
    shift(session, boris, remote, START - 17 * HOUR, 4)
    shift(session, boris, remote, START + 2 * HOUR, 1, "block")
    session.add(
        Record(
            staff=boris,
            service=service,
            client=Client(organization_id=org.id, name="Test", phone="+375290000099"),
            starts_at=START,
            ends_at=START + HOUR,
            location_id=east.id,
        )
    )
    session.execute(manager_locations.insert().values(manager_id=manager.id, location_id=east.id))
    session.add(UserGoogleCredential(user_id=manager.id, email=manager.email, secret=b"fake"))
    session.flush()
    session.add(
        ExternalBusySlot(
            user_id=manager.id, google_event_id="private", starts_at=START + HOUR, ends_at=START + 2 * HOUR
        )
    )
    session.flush()

    def slots(**filters: int) -> list[tuple[datetime, int, int]]:
        response = client.get(PATH, params={"service_id": service.id, "day": str(START.date()), **filters})
        assert response.status_code == 200, response.text
        return [(datetime.fromisoformat(s["starts_at"]), s["staff_id"], s["location_id"]) for s in response.json()]

    single = {site.id: slots(location_id=site.id) for site in (east, west, remote)}
    combined = slots()
    assert all(single.values())
    assert combined == sorted(item for group in single.values() for item in group)
    assert slots(staff_id=anna.id) == [slot for slot in combined if slot[1] == anna.id]
    assert [t for t, staff, _ in single[east.id] if staff == boris.id] == [START + 3 * HOUR]
    assert single[east.id][0][0] == START - 11 * HOUR + timedelta(minutes=7)
    assert single[west.id][-1][0] == START + 20 * HOUR - timedelta(minutes=15)
    app.dependency_overrides[current_user] = lambda: manager
    assert slots() == single[east.id]
    assert (
        client.get(
            PATH, params={"service_id": service.id, "day": str(START.date()), "location_id": west.id}
        ).status_code
        == 403
    )


@pytest.mark.parametrize(("day", "hours"), [(date(2035, 3, 11), 23), (date(2035, 11, 4), 25)])
def test_day_length_tracks_dst(day: date, hours: int) -> None:
    from app.domain.availability import Schedule, WorkingSpan
    from app.domain.location_slots import LocationSlots

    site = Location(id=17, timezone="America/New_York")
    search = LocationSlots([site], day, START - 365 * 24 * HOUR, HOUR)
    first, end = search.bounds
    assert end - first == (hours + 1) * HOUR
    slots = list(search.slots(Schedule([WorkingSpan(3, 17, (first, end))], [], [], [])))
    assert len(slots) == 4 * hours
    assert slots[-1][2] == end - HOUR - timedelta(minutes=15)


def test_busy_scopes_boundaries_order_and_duplicate_shifts() -> None:
    from app.domain._location_slots import LocationSearch

    large = 2**63 - 1
    search = LocationSearch([(8, 0, 60, 75), (large, -10, 50, 65)], 0, 15, 15)
    shifts = [
        (large, 8, (0, 75)),
        (1, large, (0, 75)),
        (1, 8, (0, 75)),
        (1, 8, (0, 75)),
        (1, None, (0, 75)),
        (1, 9, (0, 75)),
    ]
    busy = [
        (None, None, (15, 30)),
        (large, None, (0, 15)),
        (None, {large}, (30, 45)),
        (1, {8}, (45, 50)),
        (None, set(), (0, 90)),
        (1, None, (-15, 0)),
    ]
    assert search.slots(shifts, busy) == [(2, 0), (1, 0), (2, 30), (0, 30), (1, 45), (0, 45)]


def test_ignore_elapsed_days_and_preserve_grid_at_subsecond_boundaries() -> None:
    from app.domain._location_slots import LocationSearch

    assert LocationSearch([], 0, 10, 15).bounds is None
    assert LocationSearch([(9, 0, 100, 110)], 100, 10, 15).bounds is None
    search = LocationSearch([(9, 0, 100, 110), (8, -50, 0, 10)], 1, 10, 15)
    assert search.bounds == (0, 110)
    assert search.slots([(1, 9, (-21, 200))], [(1, None, (19, 84))]) == [(0, 9), (0, 84), (0, 99)]
    with pytest.raises(ValueError):
        LocationSearch([(9, 0, 10, 10)], 1, 0, 15)
