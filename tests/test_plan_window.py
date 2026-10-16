"""Once per subscription month, counted from the first payment."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from services.billing.plan_window import add_months, change_available, next_change_at, window_start
from services.billing.records import SubscriptionRecord


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def sub(*, trial_end="2026-01-31T12:00", plan=(2, 3), changed_at=None) -> SubscriptionRecord:
    return SubscriptionRecord(
        id=uuid.uuid4(), organization_id=uuid.uuid4(), stripe_customer_id=None,
        stripe_subscription_id=None, status="active", tier="standard", included_personnel=0,
        trial_end=at(trial_end) if trial_end else None, current_period_end=None,
        past_due_since=None, plan_personnel=plan[0] if plan else None,
        plan_services=plan[1] if plan else None,
        plan_changed_at=at(changed_at) if changed_at else None, created_at=at("2026-01-17T12:00"),
    )


def test_add_months_keeps_the_day_or_the_month_end():
    assert add_months(at("2026-01-31T12:00"), 1) == at("2026-02-28T12:00")
    assert add_months(at("2026-01-31T12:00"), 2) == at("2026-03-31T12:00")
    assert add_months(at("2026-01-15T00:00"), -1) == at("2025-12-15T00:00")
    assert add_months(at("2026-11-30T00:00"), 3) == at("2027-02-28T00:00")


def test_months_run_from_the_end_of_the_trial():
    s = sub()
    assert window_start(s, at("2026-02-27T00:00")) == at("2026-01-31T12:00")
    assert window_start(s, at("2026-02-28T12:00")) == at("2026-02-28T12:00")
    assert window_start(s, at("2026-03-30T00:00")) == at("2026-02-28T12:00")
    assert window_start(s, at("2026-03-31T12:00")) == at("2026-03-31T12:00")
    # During the trial: the month before the first payment.
    assert window_start(s, at("2026-01-20T00:00")) == at("2025-12-31T12:00")
    # No trial: the subscription start.
    assert window_start(sub(trial_end=None), at("2026-02-20T00:00")) == at("2026-02-17T12:00")


def test_one_change_per_month_and_the_first_choice_is_free():
    assert change_available(sub(plan=None), at("2026-02-10T00:00"))
    assert change_available(sub(changed_at=None), at("2026-02-10T00:00"))
    changed = sub(changed_at="2026-02-10T00:00")
    assert not change_available(changed, at("2026-02-27T00:00"))
    assert next_change_at(changed, at("2026-02-27T00:00")) == at("2026-02-28T12:00")
    assert change_available(changed, at("2026-02-28T12:00"))
    assert next_change_at(changed, at("2026-02-28T12:00")) is None
