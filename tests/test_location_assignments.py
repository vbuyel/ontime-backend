from itertools import product

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.domain import _assignments
from app.domain.entities import Location, Organization, Staff, User, manager_locations, staff_locations
from app.main import app


def test_change_matches_set_rules_for_every_three_site_combination() -> None:
    subsets = [{i + 1 for i in range(3) if mask & (1 << i)} for mask in range(8)]
    for current, requested, visible, restricted in product(subsets, subsets, subsets, (False, True)):
        args = current, requested, visible
        if not requested <= visible:
            with pytest.raises(_assignments.LocationDenied):
                _assignments.plan_change(*args, restricted=restricted)
        elif restricted and current.isdisjoint(visible):
            with pytest.raises(_assignments.StaffDenied):
                _assignments.plan_change(*args, restricted=True)
        else:
            plan = _assignments.plan_change(*args, restricted=restricted)
            expected = (current - visible) | requested if restricted else requested
            assert plan.add == sorted(expected - current)
            assert plan.remove == sorted(current - expected)


def test_location_index_counts_hours_only_once() -> None:
    index = _assignments.LocationIndex([(1, 8), (1, 3), (2, 8), (2, 8), (3, 5), (4, 8), (5, 8)])
    assert index.locations() == [3, 5, 8]
    assert index.locations_for(1) == [3, 8]
    assert index.locations_for(42) == []
    assert index.staff_scope({8}) == ({1, 2, 4, 5}, {2, 4, 5})
    assert index.staff_scope({3, 8}) == ({1, 2, 4, 5}, {1, 2, 4, 5})
    assert index.staff_scope(set()) == (set(), set())
    assert index.minutes_by_location({1: 120, 2: 60, 3: 30, 4: None, 5: 0, 6: 20}) == {8: {2: 60}, 5: {3: 30}}


def manager_at(session: Session, org: Organization, email: str, *sites: int) -> User:
    manager = User(
        email=email, password_hash="x", first_name="A", last_name="B", role="manager", member_organization_id=org.id
    )
    session.add(manager)
    session.flush()
    if sites:
        session.execute(manager_locations.insert(), [{"manager_id": manager.id, "location_id": i} for i in sites])
    return manager


@pytest.fixture
def sites(session: Session, org: Organization) -> tuple[int, int, int]:
    locations = [Location(organization_id=org.id, name=name) for name in ("East", "West", "North")]
    session.add_all(locations)
    session.flush()
    return tuple(site.id for site in locations)


def capture_statements(session: Session) -> list[str]:
    queries = []

    @event.listens_for(session.connection(), "before_cursor_execute")
    def capture(conn, cursor, statement, params, context, many):
        queries.append(statement)

    return queries


def test_manager_edit_preserves_hidden_sites(client: TestClient, session: Session, org: Organization, sites) -> None:
    first, second, hidden = sites
    manager = manager_at(session, org, "manager@example.org", first, second)
    staff = Staff(organization_id=org.id, name="Master")
    session.add(staff)
    session.flush()
    session.execute(staff_locations.insert(), [{"staff_id": staff.id, "location_id": i} for i in (first, hidden)])
    app.dependency_overrides[current_user] = lambda: manager
    path = f"/api/staff/{staff.id}/locations"
    assigned = select(staff_locations.c.location_id).where(staff_locations.c.staff_id == staff.id)

    assert client.put(path, json={"location_ids": [second, hidden]}).status_code == 403
    assert set(session.scalars(assigned)) == {first, hidden}
    assert client.put(path, json={"location_ids": [second, second]}).json() == {"location_ids": [second]}
    assert set(session.scalars(assigned)) == {second, hidden}
    assert client.put(path, json={"location_ids": []}).json() == {"location_ids": []}
    assert client.put(path, json={"location_ids": [first]}).status_code == 403
    assert set(session.scalars(assigned)) == {hidden}

    app.dependency_overrides[current_user] = lambda: org.owner
    assert client.put(path, json={"location_ids": [first]}).status_code == 200
    assert set(session.scalars(assigned)) == {first}


def test_manager_reassignment_skips_unchanged_links(
    client: TestClient, session: Session, org: Organization, sites
) -> None:
    first, second, third = sites
    manager = manager_at(session, org, "manager@example.org", first, second)
    app.dependency_overrides[current_user] = lambda: org.owner
    path = f"/api/managers/{manager.id}/locations"
    statements = capture_statements(session)
    assert client.put(path, json={"location_ids": [second, first, second]}).json()["location_ids"] == [first, second]
    assert not any("manager_locations" in s and s.startswith(("INSERT", "DELETE", "UPDATE")) for s in statements)
    assert client.put(path, json={"location_ids": [third, first]}).json()["location_ids"] == [first, third]
    assert client.delete(f"/api/locations/{third}").status_code == 204
    assert client.put(path, json={"location_ids": [third]}).status_code == 403
    assert client.put(path, json={"location_ids": [second]}).json()["location_ids"] == [second]
    assigned = select(manager_locations.c.location_id).where(manager_locations.c.manager_id == manager.id)
    assert list(session.scalars(assigned)) == [second]


def test_manager_list_reads_all_active_links_once(
    client: TestClient, session: Session, org: Organization, sites
) -> None:
    first, second, third = sites
    a = manager_at(session, org, "a@example.org", second, first)
    b = manager_at(session, org, "b@example.org", third)
    c = manager_at(session, org, "c@example.org", first)
    c.is_active = False
    app.dependency_overrides[current_user] = lambda: org.owner
    assert client.delete(f"/api/locations/{third}").status_code == 204
    queries = capture_statements(session)
    response = client.get("/api/managers")
    assert response.status_code == 200, response.text
    assert [(row["id"], row["location_ids"]) for row in response.json()] == [
        (a.id, [first, second]),
        (b.id, []),
        (c.id, [first]),
    ]
    assert sum(s.startswith("SELECT") and "manager_locations" in s for s in queries) == 1


def test_location_report_reuses_staff_assignments(
    client: TestClient, session: Session, org: Organization, sites
) -> None:
    app.dependency_overrides[current_user] = lambda: org.owner
    queries = capture_statements(session)
    response = client.get("/api/analytics/locations")
    assert response.status_code == 200, response.text
    assert response.json()["totals"]["locations_count"] == 3
    assert sum(s.startswith("SELECT") and "staff_locations" in s for s in queries) == 1


def test_assignments_cannot_cross_organizations(client: TestClient, session: Session, org: Organization, sites) -> None:
    director = User(email="outside@example.org", password_hash="x", first_name="C", last_name="D")
    outside = Organization(owner=director, name="Other", slug="other", unp="190000002")
    session.add(outside)
    session.flush()
    other_location = Location(organization_id=outside.id, name="Other")
    staff = Staff(organization_id=org.id, name="Master")
    other_staff = Staff(organization_id=outside.id, name="Outside")
    session.add_all([other_location, staff, other_staff])
    session.flush()
    own = manager_at(session, org, "own@example.org", sites[0])
    other = manager_at(session, outside, "outside-manager@example.org", other_location.id)
    app.dependency_overrides[current_user] = lambda: org.owner
    bad = {"location_ids": [sites[0], other_location.id]}
    assert client.put(f"/api/managers/{own.id}/locations", json=bad).status_code == 403
    assert client.put(f"/api/staff/{staff.id}/locations", json=bad).status_code == 403
    allowed = {"location_ids": [sites[0]]}
    assert client.put(f"/api/managers/{other.id}/locations", json=allowed).status_code == 404
    assert client.put(f"/api/staff/{other_staff.id}/locations", json=allowed).status_code == 404
    assert list(session.scalars(select(staff_locations.c.location_id))) == []
    assert [(r["id"], r["location_ids"]) for r in client.get("/api/managers").json()] == [(own.id, [sites[0]])]
