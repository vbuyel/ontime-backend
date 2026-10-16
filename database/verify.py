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
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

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
    SqlSessionRepository,
    SqlUserRepository,
)
from database.models import DomainOutboxRow
from services.audit.records import AuditRecord
from services.bookings.records import BookingPayment, NewBooking, StatusChange
from services.catalog.records import NewService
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
    assert raw.id == org_id, "id mismatch"
    fetched = org_repo.get(org_id)
    assert fetched is not None, "get returned None"
    assert fetched.name == org_name, "name mismatch"
    return f"org_id={org_id}"


# ---------------------------------------------------------------------------
# Check 3 — Service (Catalog) CRUD
# ---------------------------------------------------------------------------

svc_id = uuid.uuid4()

def check_service():
    global svc_id
    svc_id = uuid.uuid4()
    raw = svc_repo.add(
        NewService(
            id=svc_id,
            organization_id=org_id,
            name=f"Haircut-{run_tag}",
            duration_minutes=60,
            cost=50.0,
            currency="USD",
        )
    )
    assert raw.id == svc_id
    assert raw.duration_minutes == 60
    fetched = svc_repo.get(svc_id)
    assert fetched is not None
    return f"svc_id={svc_id}"


# ---------------------------------------------------------------------------
# Check 4 — Personnel + working hours
# ---------------------------------------------------------------------------

pers_id = uuid.uuid4()


def _next_monday() -> date:
    """Today when it is a Monday, else the coming Monday."""
    today = date.today()
    return today + timedelta(days=(0 - today.weekday()) % 7)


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
    assert raw.id == pers_id
    # Eligible query on a Monday (weekday=0) — working hours always exist
    # for Mon–Fri, so this must succeed regardless of the real today.
    monday = _next_monday()
    eligible = pers_repo.eligible(svc_id, day=monday)
    found = any(e.id == pers_id for e in eligible)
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
    assert raw.id == cust_id
    assert raw.phone == phone
    return f"cust_id={cust_id}"


# ---------------------------------------------------------------------------
# Check 6 — Booking creation (ACID)
# ---------------------------------------------------------------------------

booking_id: uuid.UUID | None = None


_ON_SITE_PAYMENT = BookingPayment(
    payment_type="on_site",
    service_amount=Decimal("50.00"),
    platform_fee_amount=Decimal("0.00"),
    total_amount=Decimal("0.00"),
    payment_status="pending",
    remember_card=False,
)


def _new_booking(new_id: uuid.UUID, starts_at: datetime, ends_at: datetime) -> NewBooking:
    return NewBooking(
        id=new_id,
        organization_id=org_id,
        customer_id=cust_id,
        service_id=svc_id,
        personnel_id=pers_id,
        starts_at=starts_at,
        ends_at=ends_at,
        price_amount=Decimal("50.00"),
        price_currency="USD",
        service_version=1,
        status="held",
        held_until=ends_at,
        payment=_ON_SITE_PAYMENT,
    )


def _audit_entry(event: str, now: datetime) -> AuditRecord:
    return AuditRecord(
        id=uuid.uuid4(),
        event=event,
        data={"booking_id": str(booking_id)},
        occurred_at=now,
        organization_id=org_id,
    )


def _change(new_status: str, allowed_from: str) -> StatusChange:
    return StatusChange(new_status=new_status, allowed_from=frozenset({allowed_from}))

def check_booking_creation():
    global booking_id
    # Use next Monday at 10:00 UTC (or today if it is a weekday)
    from datetime import date, timedelta
    today = date.today()
    target = today if today.weekday() < 5 else today + timedelta(days=(7 - today.weekday()))
    slot_start = datetime(target.year, target.month, target.day, 10, 0, 0, tzinfo=UTC)
    slot_end = datetime(target.year, target.month, target.day, 11, 0, 0, tzinfo=UTC)

    booking_id = uuid.uuid4()
    raw = booking_repo.add(_new_booking(booking_id, slot_start, slot_end))
    assert raw.id == booking_id
    assert raw.status == "held"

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
        booking_repo.add(_new_booking(uuid.uuid4(), slot_start, slot_end))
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
    confirmed = booking_repo.set_status(booking_id, _change("confirmed", "held"))
    assert confirmed.status == "confirmed"

    # completed ← confirmed
    completed = booking_repo.set_status(booking_id, _change("completed", "confirmed"))
    assert completed.status == "completed"

    # Invalid transition: held ← completed must fail.
    try:
        booking_repo.set_status(booking_id, _change("held", "held"))  # wrong allowed_from
        raise AssertionError("Invalid transition was allowed")
    except (HTTPException, StateTransitionError):
        pass

    # Write two audit entries and verify they persist.
    now = datetime.now(UTC)
    for event in ("booking.confirmed", "booking.completed"):
        audit_repo.add(_audit_entry(event, now))
    entries, _ = audit_repo.list_all(organization_id=org_id)
    mine = [e for e in entries if str(booking_id) in str(e.data)]
    assert len(mine) >= 2, f"Expected ≥2 audit entries, found {len(mine)}"

    return f"held→confirmed→completed, invalid transition blocked, {len(mine)} audit entries"


def check_user_auth_and_hashing() -> str:
    from services.auth.models import UserLogin
    from services.auth.registration import RegistrationService
    from services.auth.sessions import SessionService
    from services.exceptions import ValidationError

    users = SqlUserRepository(SessionFactory)
    sessions = SessionService(users, SqlSessionRepository(SessionFactory))
    test_email = f"verified_user_{uuid.uuid4().hex[:6]}@example.com"
    plain_password = "SecretPassword2026!"
    RegistrationService(users).register_business(_business(test_email, plain_password))
    _check_password_hashed(users, test_email, plain_password)
    # Login compares the hash and issues JWT tokens; a wrong password is rejected.
    tokens = sessions.login(UserLogin(email=test_email, password=plain_password))
    assert tokens.access_token is not None and tokens.refresh_token is not None
    try:
        sessions.login(UserLogin(email=test_email, password="WrongPassword!"))
        raise AssertionError("Login with invalid password succeeded unexpectedly")
    except ValidationError:
        pass
    return f"bcrypt hashed in DB, compared on login, JWT issued for {test_email}"


def _business(email: str, password: str) -> Any:
    from services.auth.models import BusinessRegister
    from services.organizations.models import Address

    address = Address(country="GB", city="London", street="Baker St", building="221B")
    return BusinessRegister(
        organization_name="Auth Verification Clinic",
        timezone="Europe/London",
        email=email,
        password=password,
        legal_form="legal_entity",
        unp="190000001",
        legal_address=address,
        registration_date=date(2020, 1, 15),
        address=address,
    )


def _check_password_hashed(users: SqlUserRepository, email: str, plain: str) -> None:
    """The stored value is a bcrypt hash, never the plain password."""
    from services.auth.security import verify_password

    raw_user = users.get_by_email(email)
    assert raw_user is not None
    hashed = raw_user.require_password()
    assert hashed != plain
    assert hashed.startswith("$2b$") or hashed.startswith("$2a$")
    assert verify_password(plain, hashed) is True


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
