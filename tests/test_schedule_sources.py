from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import create_autospec

from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.domain.availability import load_schedule, personal_busy
from app.domain.entities import (
    CalendarShift,
    ExternalBusySlot,
    Location,
    Organization,
    Service,
    Staff,
    User,
    UserGoogleCredential,
    manager_locations,
    staff_locations,
)
from app.domain.services.calendar_sync import CalendarSyncService
from app.main import app
from tests.conftest import Salon

START = datetime(2035, 6, 12, 8, tzinfo=UTC)
HOUR = timedelta(hours=1)
WINDOW = (START, START + HOUR)


def manager(session: Session, org: Organization, name: str) -> User:
    user = User(
        email=f"{name}@example.org",
        password_hash="x",
        first_name=name,
        last_name="A",
        member_organization_id=org.id,
        role="manager",
    )
    session.add(user)
    session.flush()
    return user


def busy(session: Session, user: User, enabled: bool = True) -> None:
    session.add(UserGoogleCredential(user_id=user.id, email=user.email, secret=b"fake", sync_enabled=enabled))
    session.flush()
    for i in (-1, 0, 1):
        session.add(
            ExternalBusySlot(
                user_id=user.id, google_event_id=str(i), starts_at=START + i * HOUR, ends_at=START + (i + 1) * HOUR
            )
        )
    session.flush()


def shift(staff: Staff, location: Location, at: datetime = START, kind: str = "shift") -> CalendarShift:
    return CalendarShift(staff_id=staff.id, location_id=location.id, kind=kind, starts_at=at, ends_at=at + HOUR)


def test_google_hours_need_one_active_assignment_to_infer_location(
    session: Session, org: Organization, salon: Salon
) -> None:
    salon.work(*WINDOW)
    first, second = [Location(organization_id=org.id, name=name) for name in ("A", "B")]
    second.is_active = False
    session.add_all((first, second))
    session.flush()
    master = salon.master

    def inferred() -> int | None:
        work = load_schedule(session, salon.sync, org, [master], WINDOW).work
        assert len(work) == 1 and work[0].span == WINDOW
        return work[0].location_id

    assert inferred() is None
    session.execute(
        staff_locations.insert(), [{"staff_id": master.id, "location_id": site.id} for site in (first, second)]
    )
    assert inferred() == first.id
    second.is_active = True
    assert inferred() is None


def test_native_shifts_outside_the_day_prevent_fallback_but_blocks_do_not(
    session: Session, org: Organization, salon: Salon
) -> None:
    salon.work(*WINDOW)
    site = Location(organization_id=org.id, name="A")
    session.add(site)
    session.flush()
    block = shift(salon.master, site, kind="block")
    session.add(block)
    schedule = load_schedule(session, salon.sync, org, [salon.master], WINDOW)
    assert schedule.blocks == [block] and len(schedule.work) == 1
    session.add(shift(salon.master, site, START + HOUR))
    schedule = load_schedule(session, salon.sync, org, [salon.master], WINDOW)
    assert schedule.blocks == [block] and not schedule.work


def test_inactive_or_unassigned_sites_do_not_create_work(session: Session, org: Organization, salon: Salon) -> None:
    site = Location(organization_id=org.id, name="A")
    session.add(site)
    session.flush()
    session.add(shift(salon.master, site))
    assert not load_schedule(session, salon.sync, org, [salon.master], WINDOW).work
    session.execute(staff_locations.insert().values(staff_id=salon.master.id, location_id=site.id))
    assert load_schedule(session, salon.sync, org, [salon.master], WINDOW).work[0].location_id == site.id
    site.is_active = False
    assert not load_schedule(session, salon.sync, org, [salon.master], WINDOW).work


def test_manager_busy_time_only_blocks_their_sites(client: TestClient, session: Session, org: Organization) -> None:
    app.dependency_overrides[current_user] = lambda: org.owner
    user = manager(session, org, "local")
    busy(session, user)
    service = Service(organization_id=org.id, title="Стрижка", duration_min=60, price=45)
    staff = [Staff(organization_id=org.id, name=name, services=[service]) for name in ("A", "B", "C")]
    sites = [Location(organization_id=org.id, name=member.name) for member in staff]
    session.add_all(staff + sites)
    session.flush()
    for member, site in zip(staff, sites, strict=True):
        session.execute(staff_locations.insert().values(staff_id=member.id, location_id=site.id))
        session.add(shift(member, site))

    def available() -> list[int]:
        response = client.get("/api/calendar/slots", params={"service_id": service.id, "day": str(START.date())})
        assert response.status_code == 200, response.text
        return sorted(slot["location_id"] for slot in response.json())

    assert available() == sorted(site.id for site in sites)
    session.execute(manager_locations.insert(), [{"manager_id": user.id, "location_id": site.id} for site in sites[:2]])
    assert available() == [sites[2].id]
    staff[2].user_id = user.id
    assert available() == sorted(site.id for site in sites[:2])
    assert personal_busy(session, org, [staff[0].id], WINDOW) == []


def test_busy_filters_users_organizations_and_touching_intervals(session: Session, org: Organization) -> None:
    active, disabled, inactive = [manager(session, org, name) for name in ("active", "disabled", "inactive")]
    inactive.is_active = False
    outsider = User(email="owner@example.org", password_hash="x", first_name="A", last_name="B")
    session.add(Organization(owner=outsider, name="Other", slug="other", unp="190000002"))
    session.flush()
    for user in (org.owner, active, disabled, inactive, outsider):
        busy(session, user, enabled=user != disabled)
    slots = personal_busy(session, org, [1], WINDOW)
    assert len(slots) == 2 and all(slot.span == WINDOW for slot in slots)
    assert {slot.user_id: slot.location_ids for slot in slots} == {org.owner_id: None, active.id: frozenset()}


def test_schedule_batches_staff_and_personal_sources(session: Session, org: Organization) -> None:
    members = [Staff(organization_id=org.id, name=str(i)) for i in range(10)]
    session.add_all(members)
    busy(session, org.owner)
    busy(session, manager(session, org, "local"))
    calendars = create_autospec(CalendarSyncService, instance=True)
    calendars.schedule.return_value = {}, []
    queries = []
    connection = session.connection()

    def count(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        if statement.startswith("SELECT"):
            queries.append(statement)

    event.listen(connection, "before_cursor_execute", count)
    try:
        schedule = load_schedule(session, calendars, org, members, WINDOW)
    finally:
        event.remove(connection, "before_cursor_execute", count)
    assert len(schedule.google) == 2
    # Assignments and sources, shifts, records, busy intervals, account scopes.
    assert len(queries) <= 5
