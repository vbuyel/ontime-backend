import logging
import re
import threading
import uuid
from collections import deque
from collections.abc import Mapping, MutableMapping
from datetime import UTC, date, datetime, time, timedelta

from psycopg.errors import ExclusionViolation
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import MultiRange, Range
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.domain._freebusy import FreeBusyPlan
from app.domain.clock import MINSK
from app.domain.entities import Credential, Organization, Record, Staff, StaffCalendar
from app.domain.errors import CalendarUnavailable, DomainError, InvalidCredential, NotFound
from app.domain.events import CalendarConflict, EventBus, RecordCancelled, RecordChanged, RecordDeclined
from app.domain.ports import CalendarEvent, CalendarSync, Span
from app.domain.scheduling import ConflictBatch
from app.domain.services.credentials import CredentialService

log = logging.getLogger(__name__)

RECORD_EVENT = re.compile(r"ontime(\d+)")  # Record.event_id
NOT_CONNECTED = "Онлайн-запись пока не подключена"

type BusyTimes = dict[str, list[Span]]
type StaffDays = dict[int, tuple[list[Span], list[Span]]]


def calendar_plan(staff: list[Staff]) -> FreeBusyPlan:
    return FreeBusyPlan(
        [
            (calendar.staff_id, calendar.hours_calendar_id, calendar.google_calendar_id)
            for member in staff
            if (calendar := member.calendar) is not None
        ]
    )


def staff_days(plan: FreeBusyPlan, spans: BusyTimes) -> StaffDays:
    return {staff: (spans[hours], spans[busy]) for staff, hours, busy in plan.complete(set(spans))}


def as_event(record: Record) -> CalendarEvent:
    client, mark = record.client, "" if record.confirmed_at else "Заявка · "
    return CalendarEvent(
        f"{mark}{record.service.title}: {client.name}", record.starts_at, record.ends_at, client.phone or ""
    )


class CalendarSyncService:
    """Google Calendar is where records live for the owner and masters. Every master has two calendars: «записи»,
    with an event per record and the master's own events, and «рабочие часы», whose events mark when the master
    works. A record event deleted or moved in Google cancels (declines, if not confirmed yet) or moves the record; the
    master's own event over a record emits CalendarConflict, as does a move onto another record (that move is undone
    in Google). A record not confirmed yet is marked «Заявка» in its event."""

    def __init__(self, session: Session, calendar: CalendarSync, credentials: CredentialService, bus: EventBus) -> None:
        self.session = session
        self.calendar = calendar
        self.credentials = credentials
        self.bus = bus

    def setup(self, org_id: int) -> None:
        """Calendars for every master without them; when Google is connected and when a master is added."""
        token = self._token(org_id)
        if token is None:
            return
        org = self.session.get_one(Organization, org_id)
        for staff in self.session.scalars(select(Staff).filter_by(organization_id=org_id, calendar=None)).all():
            records = self.calendar.create_calendar(token, f"{staff.name} · {org.name}")
            hours = self.calendar.create_calendar(token, f"{staff.name} · рабочие часы")
            staff_calendar = StaffCalendar(staff=staff, google_calendar_id=records, hours_calendar_id=hours)
            self._watch(staff_calendar, token)
            _, staff_calendar.sync_token = self.calendar.changes(token, records, None)  # a new calendar is empty
            self.session.add(staff_calendar)
            self.session.commit()

    def share(self, org: Organization, staff: Staff, email: str) -> None:
        """Both calendars; Google keeps who they are shared with, OnTime does not."""
        token = self._token(org.id)
        if staff.calendar is None or token is None:
            raise NotFound("Календарь мастера не найден, подключите Google Календарь заново")
        for calendar_id in (staff.calendar.google_calendar_id, staff.calendar.hours_calendar_id):
            self.calendar.share(token, calendar_id, email)

    def _read_busy(
        self, token: str, batches: list[list[str]], start: datetime, end: datetime, *, allow_partial: bool = False
    ) -> BusyTimes:
        pending = deque(batches)
        fetched: BusyTimes = {}
        while pending:
            batch = pending.popleft()
            try:
                response = self.calendar.busy(token, batch, start, end)
                if any(key not in response for key in batch):
                    raise CalendarUnavailable
                fetched.update((key, response[key]) for key in batch)
            except DomainError:
                if not allow_partial:
                    raise
                # One inaccessible calendar can fail a group. Retry each ID at most once.
                if len(batch) > 1:
                    pending.extend([key] for key in batch)
        return fetched

    def hours_and_busy(self, org_id: int, staff: list[Staff], start: datetime, end: datetime) -> StaffDays:
        """Master id → (working hours, busy time). Reports always read fresh calendar data."""
        token = self._token(org_id)
        if token is None:
            return {}
        plan = calendar_plan(staff)
        return staff_days(plan, self._read_busy(token, plan.missing(set()), start, end))

    def cached_hours_and_busy_many(
        self,
        staff_by_org: Mapping[int, list[Staff]],
        day: date,
        cache: MutableMapping[tuple[int, str, date], list[Span]],
        lock: threading.Lock,
    ) -> tuple[dict[int, StaffDays], bool]:
        """Catalog only. Disable date filtering if all connected accounts queried were unavailable."""
        plans = {org: calendar_plan(members) for org, members in staff_by_org.items()}
        spans: dict[int, BusyTimes] = {}
        missing: dict[int, list[list[str]]] = {}
        for org, plan in plans.items():
            keys = plan.calendars
            with lock:
                spans[org] = {key: value for key in keys if (value := cache.get((org, key, day))) is not None}
            if batches := plan.missing(set(spans[org])):
                missing[org] = batches

        attempted = unavailable = 0
        if missing:
            creds = select(Credential).where(Credential.organization_id.in_(missing), Credential.kind == "google")
            start = datetime.combine(day, time(), MINSK)
            end = start + timedelta(days=1)
            for cred in self.session.scalars(creds).all():
                org = cred.organization_id
                attempted += 1
                try:
                    token = self.credentials.vault.open(cred.secret)["refresh_token"]
                    fetched = self._read_busy(token, missing[org], start, end)
                except InvalidCredential:
                    continue
                except CalendarUnavailable:
                    unavailable += 1
                    continue
                # Publish only after every batch for this organization succeeded.
                with lock:
                    for key, value in fetched.items():
                        cache[org, key, day] = value
                spans[org].update(fetched)

        result = {org: days for org, plan in plans.items() if (days := staff_days(plan, spans[org]))}
        return result, attempted > 0 and unavailable == attempted

    def schedule(
        self, org_id: int, staff: list[Staff], start: datetime, end: datetime, native: set[int]
    ) -> tuple[dict[int, list[Span]], list[tuple[int, str, str, Span]]]:
        token = self._token(org_id)
        if token is None:
            return {}, []
        batches = calendar_plan(staff).hours(native)
        working = self._read_busy(token, batches, start, end, allow_partial=True)
        hours: dict[int, list[Span]] = {}
        events: list[tuple[int, str, str, Span]] = []
        for member in staff:
            calendar = member.calendar
            if calendar is None:
                continue
            try:
                if member.id not in native:
                    if calendar.hours_calendar_id not in working:
                        raise CalendarUnavailable
                    hours[member.id] = working[calendar.hours_calendar_id]
                external = self.calendar.events_between(token, calendar.google_calendar_id, start, end)
                events.extend(
                    (member.id, calendar.google_calendar_id, key, (event.starts_at, event.ends_at))
                    for key, event in external.items()
                    if not RECORD_EVENT.fullmatch(key)
                )
            except DomainError:
                hours.pop(member.id, None)
                log.warning("Google availability unavailable for master %s", member.id)
        return hours, events

    def write(self, record: Record) -> None:
        calendar, token = record.staff.calendar, self._token(record.staff.organization_id)
        if calendar is None or token is None:
            raise NotFound(NOT_CONNECTED)
        self.calendar.put(token, calendar.google_calendar_id, record.event_id, as_event(record))

    def erase(self, record: Record) -> None:
        self.erase_from(record.staff, record.event_id)

    def erase_from(self, staff: Staff, event_id: str) -> None:
        calendar, token = staff.calendar, self._token(staff.organization_id)
        if calendar is not None and token is not None:
            self.calendar.delete(token, calendar.google_calendar_id, event_id)

    def on_push(self, channel_id: str) -> None:
        """Google says a watched calendar changed; pushes of renewed-away channels are ignored."""
        staff_calendar = self.session.scalar(
            select(StaffCalendar).filter_by(watch_channel_id=channel_id).with_for_update()
        )
        if staff_calendar is not None:
            self._pull(staff_calendar)

    def poll(self) -> None:
        """Pulls every calendar: pushes are not guaranteed."""
        for staff_id in self.session.scalars(select(StaffCalendar.staff_id)).all():
            staff_calendar = self.session.get_one(StaffCalendar, staff_id, with_for_update=True)
            try:
                self._pull(staff_calendar)
            except Exception:
                self.session.rollback()
                log.exception("Calendar of master %s failed to sync", staff_id)

    def renew_watches(self, now: datetime) -> None:
        expiring = self.session.scalars(
            select(StaffCalendar).where(
                (StaffCalendar.watch_expires_at.is_(None)) | (StaffCalendar.watch_expires_at < now + timedelta(days=1))
            )
        ).all()
        for staff_calendar in expiring:
            if token := self._token(staff_calendar.staff.organization_id):
                self._watch(staff_calendar, token)
                self.session.commit()

    def _pull(self, staff_calendar: StaffCalendar) -> None:
        org_id = staff_calendar.staff.organization_id
        token = self._token(org_id)
        if token is None:
            self.session.rollback()
            return
        changes, staff_calendar.sync_token = self.calendar.changes(
            token, staff_calendar.google_calendar_id, staff_calendar.sync_token
        )
        events: list[object] = []
        pending: list[CalendarEvent] = []

        def flush_pending() -> None:
            if pending:
                events.extend(self._calendar_conflicts(org_id, staff_calendar.staff_id, pending))
                pending.clear()

        for event_id, event in changes.items():
            if match := RECORD_EVENT.fullmatch(event_id):
                # Apply earlier calendar conflicts before a booking can move or disappear.
                flush_pending()
                record = self.session.get(Record, int(match[1]))
                if record is None or record.staff_id != staff_calendar.staff_id:
                    continue  # cancelled in OnTime
                if record.platform_managed:
                    if event is not None and (event.starts_at, event.ends_at) != (record.starts_at, record.ends_at):
                        self.write(record)
                    continue
                if event is None:
                    removed = RecordCancelled if record.confirmed_at else RecordDeclined
                    events.append(removed(org_id, record.data()))
                    self.session.delete(record)
                elif (event.starts_at, event.ends_at) != (record.starts_at, record.ends_at):
                    events += self._move(org_id, record, event)
            elif event is not None and event.ends_at > datetime.now(UTC):
                if event.starts_at < event.ends_at:
                    pending.append(event)
                else:
                    # Preserve the old comparison for degenerate events outside PostgreSQL range semantics.
                    flush_pending()
                    span = (staff_calendar.staff_id, event.starts_at, event.ends_at)
                    events.extend(CalendarConflict(org_id, event, row.data()) for row in self._overlapping(span))
        flush_pending()
        self.session.commit()
        for domain_event in events:
            self.bus.publish(domain_event)

    def _calendar_conflicts(
        self, org_id: int, staff_id: int, pending: list[CalendarEvent]
    ) -> list[CalendarConflict]:
        batch = ConflictBatch([(event.starts_at, event.ends_at) for event in pending])
        windows = MultiRange([Range(start, end) for start, end in batch.windows()])
        query = (
            select(Record)
            .options(joinedload(Record.client), joinedload(Record.service), joinedload(Record.staff))
            .where(
                Record.staff_id == staff_id,
                func.tstzrange(Record.starts_at, Record.ends_at).bool_op("&&")(windows),
            )
            .order_by(Record.starts_at)
        )
        records = [row.data() for row in self.session.scalars(query)]
        matches = batch.matches((row.starts_at, row.ends_at) for row in records)
        return [
            CalendarConflict(org_id, event, records[i])
            for event, (first, stop) in zip(pending, matches, strict=True)
            for i in range(first, stop)
        ]

    def _move(self, org_id: int, record: Record, event: CalendarEvent) -> list[object]:
        """The record follows its event, unless the new time is another record's: then the event goes back."""
        try:
            with self.session.begin_nested():
                record.starts_at, record.ends_at = event.starts_at, event.ends_at
                self.session.flush()
        except IntegrityError as error:
            if not isinstance(error.orig, ExclusionViolation):
                raise
            self.session.refresh(record)
            self.write(record)
            span = (record.staff_id, event.starts_at, event.ends_at)
            return [CalendarConflict(org_id, event, other.data()) for other in self._overlapping(span, record.id)]
        return [RecordChanged(org_id, record.data())]

    def _overlapping(self, span: tuple[int, datetime, datetime], but: int = 0) -> list[Record]:
        staff_id, start, end = span
        query = select(Record).where(
            Record.staff_id == staff_id, Record.starts_at < end, Record.ends_at > start, Record.id != but
        )
        return list(self.session.scalars(query))

    def _watch(self, staff_calendar: StaffCalendar, token: str) -> None:
        channel_id = str(uuid.uuid4())
        staff_calendar.watch_expires_at = self.calendar.watch(token, staff_calendar.google_calendar_id, channel_id)
        staff_calendar.watch_channel_id = channel_id

    def _token(self, org_id: int) -> str | None:
        """The refresh token of the organization's Google account, None when Google is not connected."""
        secret = self.credentials.own(org_id, "google")
        return secret["refresh_token"] if secret else None
