"""Tests for database query optimizations, indexing, and batch availability."""
from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from database.models.booking import BookingRow
from database.models.catalog import ServiceRow
from database.models.personnel import PersonnelRow, PersonnelServiceRow
from database.models.user import PasswordResetTokenRow, RefreshTokenRow
from services.availability.models import Slot
from services.availability.service import AvailabilityService
from services.catalog.models import OfferedService
from services.personnel.models import Personnel


def test_model_indexes_defined() -> None:
    """Verify all new performance indexes exist on ORM metadata."""
    # 1. Refresh & Reset Token unique hash indexes
    refresh_idx_names = {idx.name for idx in RefreshTokenRow.__table__.indexes}
    assert "ix_refresh_tokens_hash" in refresh_idx_names
    token_hash_idx = next(i for i in RefreshTokenRow.__table__.indexes if i.name == "ix_refresh_tokens_hash")
    assert token_hash_idx.unique is True

    reset_idx_names = {idx.name for idx in PasswordResetTokenRow.__table__.indexes}
    assert "ix_password_reset_tokens_hash" in reset_idx_names
    reset_hash_idx = next(i for i in PasswordResetTokenRow.__table__.indexes if i.name == "ix_password_reset_tokens_hash")
    assert reset_hash_idx.unique is True

    # 2. Bookings covering and pagination indexes
    booking_idx_names = {idx.name for idx in BookingRow.__table__.indexes}
    assert "ix_bookings_active_personnel_window" in booking_idx_names
    assert "ix_bookings_org_created_id" in booking_idx_names

    # 3. Personnel pagination and service indexes
    pers_idx_names = {idx.name for idx in PersonnelRow.__table__.indexes}
    assert "ix_personnel_org_created_id" in pers_idx_names

    ps_idx_names = {idx.name for idx in PersonnelServiceRow.__table__.indexes}
    assert "ix_personnel_services_service_id" in ps_idx_names
    assert "ix_personnel_services_service_personnel" in ps_idx_names

    # 4. Catalog pagination index
    svc_idx_names = {idx.name for idx in ServiceRow.__table__.indexes}
    assert "ix_services_org_created_id" in svc_idx_names


def test_availability_service_batch_query_execution() -> None:
    """Verify AvailabilityService uses get_occupied_intervals in 1 batch call instead of N per-slot calls."""
    catalog = MagicMock()
    catalog.get.return_value = OfferedService(
        id=str(uuid.uuid4()),
        organization_id=str(uuid.uuid4()),
        name="Haircut",
        duration_minutes=60,
        cost=50.0,
        currency="USD",
        version=1,
        active=True,
    )

    p1_id = str(uuid.uuid4())
    p2_id = str(uuid.uuid4())
    personnel = MagicMock()
    personnel.eligible.return_value = [
        Personnel(
            id=p1_id,
            organization_id="org1",
            name="Alice",
            service_ids=set(),
            work_start=time(9, 0),
            work_end=time(12, 0),
        ),
        Personnel(
            id=p2_id,
            organization_id="org1",
            name="Bob",
            service_ids=set(),
            work_start=time(9, 0),
            work_end=time(12, 0),
        ),
    ]

    is_occupied_mock = MagicMock()

    target_day = date(2026, 10, 1)
    # Alice has a booking from 10:00 to 11:00
    b_start = datetime(2026, 10, 1, 10, 0, tzinfo=timezone.utc)
    b_end = datetime(2026, 10, 1, 11, 0, tzinfo=timezone.utc)

    batch_called = False

    def fake_get_occupied_intervals(pids, start, end):
        nonlocal batch_called
        batch_called = True
        assert p1_id in pids and p2_id in pids
        return {
            p1_id: [(b_start, b_end)],
            p2_id: [],
        }

    service = AvailabilityService(
        catalog=catalog,
        personnel=personnel,
        is_occupied=is_occupied_mock,
        get_occupied_intervals=fake_get_occupied_intervals,
    )

    slots = service.slots(service_id="svc1", day=target_day)

    # Must have used batch path
    assert batch_called is True
    # is_occupied must NOT have been called at all!
    assert is_occupied_mock.call_count == 0

    # Alice should have:
    # 9:00 - 10:00 (free)
    # 9:30 - 10:30 (overlaps with 10:00 - 11:00 -> blocked)
    # 10:00 - 11:00 (overlaps -> blocked)
    # 10:30 - 11:30 (overlaps -> blocked)
    # 11:00 - 12:00 (free)
    alice_slots = [s for s in slots if s.personnel_id == p1_id]
    alice_starts = [s.start.strftime("%H:%M") for s in alice_slots]
    assert alice_starts == ["09:00", "11:00"]

    # Bob has no bookings, from 9:00 to 12:00 in 60-min slots stepped by 30 mins:
    # 9:00, 9:30, 10:00, 10:30, 11:00 (5 slots)
    bob_slots = [s for s in slots if s.personnel_id == p2_id]
    assert len(bob_slots) == 5


def test_revoke_user_tokens_bulk_update_statement() -> None:
    """Verify SqlUserRepository.revoke_user_tokens executes a bulk UPDATE statement."""
    from database.repositories.user import SqlUserRepository

    mock_session = MagicMock()
    mock_session_factory = MagicMock()
    mock_session_factory.return_value.__enter__.return_value = mock_session
    mock_session.begin.return_value.__enter__.return_value = mock_session

    repo = SqlUserRepository(mock_session_factory)
    test_user_id = uuid.uuid4()
    repo.revoke_user_tokens(test_user_id)

    # Verify session.execute was called with an UPDATE statement
    assert mock_session.execute.called
    stmt = mock_session.execute.call_args[0][0]
    compiled = str(stmt.compile())
    assert "UPDATE refresh_tokens" in compiled
    assert "SET" in compiled and "revoked=" in compiled
    assert "user_id =" in compiled


def test_booking_repository_get_occupied_intervals_empty() -> None:
    """Verify get_occupied_intervals returns empty dict immediately when personnel_ids is empty."""
    from database.repositories.booking import SqlBookingRepository

    mock_session_factory = MagicMock()
    repo = SqlBookingRepository(mock_session_factory)

    result = repo.get_occupied_intervals([], datetime.now(timezone.utc), datetime.now(timezone.utc))
    assert result == {}
    assert not mock_session_factory.called


def test_booking_repository_get_occupied_intervals_query_statement() -> None:
    """Verify get_occupied_intervals executes a single SELECT with IN clause and status filter."""
    from database.repositories.booking import SqlBookingRepository

    mock_session = MagicMock()
    mock_session_factory = MagicMock()
    mock_session_factory.return_value.__enter__.return_value = mock_session

    pid1 = uuid.uuid4()
    pid2 = uuid.uuid4()
    start_ts = datetime(2026, 10, 1, 9, 0, tzinfo=timezone.utc)
    end_ts = datetime(2026, 10, 1, 17, 0, tzinfo=timezone.utc)

    # Return 1 booking for pid1
    mock_session.execute.return_value.all.return_value = [
        (pid1, start_ts, end_ts)
    ]

    repo = SqlBookingRepository(mock_session_factory)
    result = repo.get_occupied_intervals([pid1, pid2], start_ts, end_ts)

    assert mock_session.execute.called
    stmt = mock_session.execute.call_args[0][0]
    compiled = str(stmt.compile())
    assert "SELECT bookings.personnel_id, bookings.starts_at, bookings.ends_at" in compiled
    assert "FROM bookings" in compiled
    assert "bookings.personnel_id IN" in compiled

    assert pid1 in result
    assert result[pid1] == [(start_ts, end_ts)]
    assert pid2 not in result
