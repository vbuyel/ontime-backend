"""When the organization may change its fixed plan: once per subscription month.

Subscription months run from the first payment (the end of the trial; the subscription start
when there was no trial): anchor, anchor + 1 month, anchor + 2 months, ... The trial counts as
the month before the anchor. The first choice of a plan is free and does not use the month's
change.
"""
from __future__ import annotations

import calendar
from datetime import datetime

from .records import SubscriptionRecord


def add_months(moment: datetime, months: int) -> datetime:
    """Same day and time *months* later (or earlier); the 31st falls back to the month's last day."""
    index = moment.year * 12 + moment.month - 1 + months
    year, month = divmod(index, 12)
    day = min(moment.day, calendar.monthrange(year, month + 1)[1])
    return moment.replace(year=year, month=month + 1, day=day)


def _anchor(sub: SubscriptionRecord) -> datetime:
    return sub.trial_end or sub.created_at


def _month_index(anchor: datetime, now: datetime) -> int:
    """Which subscription month *now* falls into (negative before the anchor)."""
    months = (now.year - anchor.year) * 12 + now.month - anchor.month
    if add_months(anchor, months) > now:
        months -= 1
    return months


def window_start(sub: SubscriptionRecord, now: datetime) -> datetime:
    """Start of the subscription month that contains *now*."""
    anchor = _anchor(sub)
    return add_months(anchor, _month_index(anchor, now))


def change_available(sub: SubscriptionRecord, now: datetime) -> bool:
    if sub.plan_personnel is None or sub.plan_changed_at is None:
        return True
    return sub.plan_changed_at < window_start(sub, now)


def next_change_at(sub: SubscriptionRecord, now: datetime) -> datetime | None:
    """When the next change opens; ``None`` while one is available now."""
    if change_available(sub, now):
        return None
    anchor = _anchor(sub)
    return add_months(anchor, _month_index(anchor, now) + 1)
