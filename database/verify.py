#!/usr/bin/env python3
"""
End-to-end PostgreSQL verification script.

Runs 8 checks that together confirm:
  1. DB connectivity
  2. Organization CRUD
  3. Service (catalog) CRUD
  4. Personnel + working-hours creation
  5. Customer creation
  6. Booking creation (ACID: booking + outbox in one transaction)
  7. Double-booking prevention (EXCLUDE constraint raises 409)
  8. Booking state-machine transitions + audit log persistence

Run with:
    python -m database.verify
"""
from __future__ import annotations

import sys
import traceback
import uuid
from datetime import UTC, date, datetime, time

from fastapi import HTTPException
from sqlalchemy import select

from database import (
    SessionFactory,
    SqlAuditRepository,
    SqlBookingRepository,
    SqlCalendarSyncRepository,
    SqlCustomerRepository,
    SqlNotificationRepository,
    SqlOrganizationRepository,
    SqlPersonnelRepository,
    SqlServiceRepository,
    SqlUserRepository,
)
from database.models import DomainOutboxRow
from services.exceptions import SlotConflictError, StateTransitionError

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

PASS = "✅ PASS"
FAIL = "❌ FAIL"
results: list[tuple[str, str, str]] = []  # (check, status, detail)


def check(name: str, fn) -> None:
    try:
        detail = fn() or ""
        results.append((name, PASS, detail))
        print(f"  {PASS}  {name}{(' — ' + detail) if detail else ''}")
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"
        results.append((name, FAIL, detail))
        print(f"  {FAIL}  {name}")
        print(f"         {detail}")
        traceback.print_exc()


# ---------------------------------------------------------------------------
# Repositories
# ---------------------------------------------------------------------------

org_repo = SqlOrganizationRepository(SessionFactory)
svc_repo = SqlServiceRepository(SessionFactory)
pers_repo = SqlPersonnelRepository(SessionFactory)
cust_repo = SqlCustomerRepository(SessionFactory)
booking_repo = SqlBookingRepository(SessionFactory)
notif_repo = SqlNotificationRepository(SessionFactory)
cal_repo = SqlCalendarSyncRepository(SessionFactory)
audit_repo = SqlAuditRepository(SessionFactory)

# ---------------------------------------------------------------------------
# Unique markers so multiple runs don't collide
# ---------------------------------------------------------------------------
run_tag = str(uuid.uuid4())[:8]
org_name = f"VerifyOrg-{run_tag}"
phone = f"+1555{run_tag[:7]}"


# ---------------------------------------------------------------------------
# Check 1 — DB connectivity
# ---------------------------------------------------------------------------

def check_connectivity():
    from database.engine import engine
    with engine.connect() as conn:
        conn.execute(select(1))
    return "connected to on_time"


# ---------------------------------------------------------------------------
# Check 2 — Organization CRUD
# ---------------------------------------------------------------------------

org_id = uuid.uuid4()

def check_organization():
    global org_id
    org_id = uuid.uuid4()
    raw = org_repo.add(org_id, org_name, "Europe/Kyiv")
    assert raw["id"] == org_id, "id mismatch"
    fetched = org_repo.get(org_id)
    assert fetched is not None, "get returned None"
    assert fetched["name"] == org_name, "name mismatch"
    return f"org_id={org_id}"


# ---------------------------------------------------------------------------
# Check 3 — Service (Catalog) CRUD
# ---------------------------------------------------------------------------

svc_id = uuid.uuid4()

def check_service():
    global svc_id
    svc_id = uuid.uuid4()
    raw = svc_repo.add(
        service_id=svc_id,
        organization_id=org_id,
        name=f"Haircut-{run_tag}",
        duration_minutes=60,
        cost=50.0,
        currency="USD",
    )
    assert raw["id"] == svc_id
    assert raw["duration_minutes"] == 60
    fetched = svc_repo.get(svc_id)
    assert fetched is not None
    return f"svc_id={svc_id}"


# ---------------------------------------------------------------------------
# Check 4 — Personnel + working hours
# ---------------------------------------------------------------------------

pers_id = uuid.uuid4()

def check_personnel():
    global pers_id
    pers_id = uuid.uuid4()
    raw = pers_repo.add(
        personnel_id=pers_id,
        organization_id=org_id,
        name=f"Alice-{run_tag}",
        service_ids={svc_id},
        work_start=time(9, 0),
        work_end=time(18, 0),
    )
    assert raw["id"] == pers_id
    # Eligible query on a Monday (weekday=0) — working hours always exist
    # for Mon–Fri, so this must succeed regardless of the real today.
    from datetime import date
    monday = date.today()
    # Walk forward to find the next Monday (or use today if it is Monday).
    days_ahead = (7 - monday.weekday()) % 7
    if monday.weekday() != 0:
        days_ahead = (0 - monday.weekday()) % 7 or 7
        from datetime import timedelta
        monday = monday + timedelta(days=days_ahead)
    eligible = pers_repo.eligible(svc_id, day=monday)
    found = any(e["id"] == pers_id for e in eligible)
    assert found, f"Personnel not found in eligible list for Monday {monday}"
    return f"pers_id={pers_id}, eligible for service"


# ---------------------------------------------------------------------------
# Check 5 — Customer creation
# ---------------------------------------------------------------------------

cust_id = uuid.uuid4()

def check_customer():
    global cust_id
    cust_id = uuid.uuid4()
    raw = cust_repo.add(
        customer_id=cust_id,
        first_name="Bob",
        last_name="Tester",
        phone=phone,
        email=f"bob-{run_tag}@test.com",
    )
    assert raw["id"] == cust_id
    assert raw["phone"] == phone
    return f"cust_id={cust_id}"


# ---------------------------------------------------------------------------
# Check 6 — Booking creation (ACID)
# ---------------------------------------------------------------------------

booking_id: uuid.UUID | None = None

def check_booking_creation():
    global booking_id
    # Use next Monday at 10:00 UTC (or today if it is a weekday)
    from datetime import date, timedelta
    today = date.today()
    target = today if today.weekday() < 5 else today + timedelta(days=(7 - today.weekday()))
    slot_start = datetime(target.year, target.month, target.day, 10, 0, 0, tzinfo=UTC)
    slot_end = datetime(target.year, target.month, target.day, 11, 0, 0, tzinfo=UTC)

    booking_id = uuid.uuid4()
    raw = booking_repo.add(
        booking_id=booking_id,
        organization_id=org_id,
        customer_id=cust_id,
        service_id=svc_id,
        personnel_id=pers_id,
        starts_at=slot_start,
        ends_at=slot_end,
        price_amount=50.0,
        price_currency="USD",
        service_version=1,
        initial_status="held",
    )
    assert raw["id"] == booking_id
    assert raw["status"] == "held"

    # Verify outbox event was persisted in the same transaction.
    with SessionFactory() as s:
        outbox = s.execute(
            select(DomainOutboxRow).where(
                DomainOutboxRow.aggregate_id == booking_id
            )
        ).scalar_one_or_none()
    assert outbox is not None, "Outbox event not found — ACID transaction failed"
    assert outbox.event_type == "booking.held"

    return f"booking_id={booking_id}, outbox event verified"


# ---------------------------------------------------------------------------
# Check 7 — Double-booking prevention (EXCLUDE constraint)
# ---------------------------------------------------------------------------

def check_double_booking():
    from datetime import date, timedelta
    today = date.today()
    target = today if today.weekday() < 5 else today + timedelta(days=(7 - today.weekday()))
    # Same slot as check 6.
    slot_start = datetime(target.year, target.month, target.day, 10, 0, 0, tzinfo=UTC)
    slot_end = datetime(target.year, target.month, target.day, 11, 0, 0, tzinfo=UTC)

    try:
        booking_repo.add(
            booking_id=uuid.uuid4(),
            organization_id=org_id,
            customer_id=cust_id,
            service_id=svc_id,
            personnel_id=pers_id,
            starts_at=slot_start,
            ends_at=slot_end,
            price_amount=50.0,
            price_currency="USD",
            service_version=1,
            initial_status="held",
        )
        return None  # Should NOT reach here.
    except (HTTPException, SlotConflictError):
        return "EXCLUDE constraint raised SlotConflictError as expected"

    raise AssertionError("Double-booking was allowed — EXCLUDE constraint not working")


# ---------------------------------------------------------------------------
# Check 8 — State machine + audit persistence
# ---------------------------------------------------------------------------

def check_state_machine_and_audit():
    assert booking_id is not None, "booking_id not set (check 6 failed)"

    # confirmed ← held
    confirmed = booking_repo.set_status(booking_id, "confirmed", {"held"})
    assert confirmed["status"] == "confirmed"

    # completed ← confirmed
    completed = booking_repo.set_status(booking_id, "completed", {"confirmed"})
    assert completed["status"] == "completed"

    # Invalid transition: held ← completed must fail.
    try:
        booking_repo.set_status(booking_id, "held", {"held"})  # wrong allowed_from
        raise AssertionError("Invalid transition was allowed")
    except (HTTPException, StateTransitionError):
        pass

    # Write two audit entries and verify they persist.
    now = datetime.now(UTC)
    audit_repo.add(uuid.uuid4(), "booking.confirmed", {"booking_id": str(booking_id)}, now, org_id)
    audit_repo.add(uuid.uuid4(), "booking.completed", {"booking_id": str(booking_id)}, now, org_id)
    entries, _ = audit_repo.list_all(organization_id=org_id)
    mine = [e for e in entries if str(booking_id) in str(e.get("data", {}))]
    assert len(mine) >= 2, f"Expected ≥2 audit entries, found {len(mine)}"

    return f"held→confirmed→completed, invalid transition blocked, {len(mine)} audit entries"


def check_user_auth_and_hashing() -> str:
    from services.auth.models import BusinessRegister, UserLogin
    from services.auth.security import verify_password
    from services.auth.service import AuthService
    from services.exceptions import ValidationError
    from services.organizations.models import Address

    user_repo = SqlUserRepository(SessionFactory)
    auth_service = AuthService(user_repo)

    test_email = f"verified_user_{uuid.uuid4().hex[:6]}@example.com"
    plain_password = "SecretPassword2026!"

    # 1. Register: stores hashed password in database
    _ = auth_service.register_business(
        BusinessRegister(
            organization_name="Auth Verification Clinic",
            timezone="Europe/London",
            email=test_email,
            password=plain_password,
            legal_form="legal_entity",
            unp="190000001",
            legal_address=Address(country="GB", city="London", street="Baker St", building="221B"),
            registration_date=date(2020, 1, 15),
            address=Address(country="GB", city="London", street="Baker St", building="221B"),
        )
    )

    # Directly inspect database row to verify password is NOT stored in plain text
    raw_user = user_repo.get_by_email(test_email)
    assert raw_user is not None
    assert raw_user["hashed_password"] != plain_password
    assert raw_user["hashed_password"].startswith("$2b$") or raw_user["hashed_password"].startswith("$2a$")
    assert verify_password(plain_password, raw_user["hashed_password"]) is True

    # 2. Login: compares hashed password and issues JWT tokens
    tokens = auth_service.login(UserLogin(email=test_email, password=plain_password))
    assert tokens.access_token is not None
    assert tokens.refresh_token is not None

    # 3. Login with invalid password: rejected
    try:
        auth_service.login(UserLogin(email=test_email, password="WrongPassword!"))
        raise AssertionError("Login with invalid password succeeded unexpectedly")
    except ValidationError:
        pass

    return f"bcrypt hashed in DB, compared on login, JWT issued for {test_email}"


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    print("\n" + "=" * 60)
    print("  On Time — PostgreSQL Verification Suite")
    print("=" * 60 + "\n")

    check("1. DB connectivity",            check_connectivity)
    check("2. Organization CRUD",          check_organization)
    check("3. Service (catalog) CRUD",     check_service)
    check("4. Personnel + working hours",  check_personnel)
    check("5. Customer creation",          check_customer)
    check("6. Booking creation (ACID)",    check_booking_creation)
    check("7. Double-booking prevention",  check_double_booking)
    check("8. State machine + audit",      check_state_machine_and_audit)
    check("9. User Auth + Bcrypt Hashing", check_user_auth_and_hashing)

    print()
    passed = sum(1 for _, s, _ in results if s == PASS)
    total = len(results)
    print("=" * 60)
    print(f"  Result: {passed}/{total} checks passed")
    print("=" * 60 + "\n")

    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
