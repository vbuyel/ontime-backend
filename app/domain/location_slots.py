"""Plan one calendar read across sites while preserving each site's local day."""

from collections.abc import Iterator
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.domain._location_slots import LocationSearch
from app.domain.availability import Schedule
from app.domain.entities import Location
from app.domain.ports import Span
from app.domain.scheduling import _EPOCH, _TICK, STEP, _bounds, _ticks


class LocationSlots:
    def __init__(self, locations: list[Location], day: date, now: datetime, duration: timedelta) -> None:
        days = []
        for location in locations:
            start = datetime.combine(day, time(), ZoneInfo(location.timezone))
            end = start + timedelta(days=1)
            days.append((location.id, _ticks(start), _ticks(end), _ticks(end + duration)))
        self._search = LocationSearch(days, _ticks(now), duration // _TICK, STEP // _TICK)

    @property
    def bounds(self) -> Span | None:
        if (bounds := self._search.bounds) is None:
            return None
        return _EPOCH + bounds[0] * _TICK, _EPOCH + bounds[1] * _TICK

    def slots(self, schedule: Schedule) -> Iterator[tuple[int, int, datetime]]:
        shifts = [(s.staff_id, s.location_id, _bounds(s.span)) for s in schedule.work]
        busy: list[tuple[int | None, frozenset[int] | None, tuple[int, int]]] = [
            (item.staff_id, None, _bounds((item.starts_at, item.ends_at))) for item in schedule.blocks
        ]
        busy.extend((r.staff_id, None, _bounds((r.starts_at, r.ends_at))) for r in schedule.records)
        busy.extend((g.staff_id, g.location_ids, _bounds(g.span)) for g in schedule.google)
        for index, ticks in self._search.slots(shifts, busy):
            shift = schedule.work[index]
            at = (_EPOCH + ticks * _TICK).astimezone(shift.span[0].tzinfo)
            assert shift.location_id is not None
            yield shift.staff_id, shift.location_id, at
