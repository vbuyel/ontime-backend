"""The overdue penalty scale (open question A.10, answered)."""
from __future__ import annotations


def penalty_percentage(days_overdue: int, deletion_days: int = 28) -> int:
    """Surcharge in percent for an invoice overdue by *days_overdue* full days.

    ====================  =====
    days overdue          extra
    ====================  =====
    0 .. 6                20 %
    7 .. 13               40 %
    14 .. 27              60 %   (the old code left 21..27 undefined; A.10: stays 60 %)
    >= deletion_days      60 %   (the organization is deleted by the job)
    ====================  =====
    """
    if days_overdue < 0:
        return 0
    if days_overdue < 7:
        return 20
    if days_overdue < 14:
        return 40
    return 60
