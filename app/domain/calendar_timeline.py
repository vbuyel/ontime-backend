"""Project calendar entries to native sort keys without passing client details or event descriptions."""

from app.domain import _timeline
from app.domain.availability import Schedule, WorkingSpan
from app.domain.entities import CalendarEventEntry
from app.domain.scheduling import _ticks


def work_key(work: WorkingSpan, kind: str = "shift") -> str:
    return f"{kind}:{work.shift_id}" if work.shift_id else f"shift:google:{work.staff_id}:{work.span[0].timestamp()}"


class CalendarView(_timeline.CalendarView):
    def select(
        self, schedule: Schedule, meetings: list[CalendarEventEntry], staff_user: int | None, can_manage: bool
    ) -> _timeline.Timeline:
        meetings = meetings if can_manage and self.includes("org_event") else []
        blocks = schedule.blocks if self.includes("block") else ()
        busy = schedule.google if can_manage and self.includes("google_busy") else ()
        return self.plan(
            shifts=[(s.location_id, _ticks(s.span[0]), work_key(s)) for s in schedule.work],
            bookings=[(r.location_id, _ticks(r.starts_at), f"booking:{r.id}") for r in schedule.records],
            blocks=[(b.location_id, _ticks(b.starts_at), f"block:{b.id}") for b in blocks],
            meetings=[(_ticks(e.starts_at), e.id, e.author_id, [u.id for u in e.participants]) for e in meetings],
            staff_user=staff_user,
            busy=[(_ticks(b.span[0]), b.key, b.location_ids) for b in busy],
        )
