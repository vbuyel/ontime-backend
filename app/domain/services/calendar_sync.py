import logging
import re
import threading
import uuid
from collections.abc import Mapping, MutableMapping
from datetime import UTC, date, datetime, time, timedelta

from psycopg.errors import ExclusionViolation
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import MultiRange, Range
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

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
FREEBUSY_BATCH_SIZE = 50  # Google Calendar freeBusy accepts at most 50 calendars per request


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

    def hours_and_busy(
        self, org_id: int, staff: list[Staff], start: datetime, end: datetime
    ) -> dict[int, tuple[list[Span], list[Span]]]:
        """Master id → (working hours, busy time) between `start` and `end`; masters without calendars are left out."""
        token = self._token(org_id)
        calendars = [member.calendar for member in staff if member.calendar]
        if token is None or not calendars:
            return {}
        ids = [i for c in calendars for i in (c.hours_calendar_id, c.google_calendar_id)]
        busy = self.calendar.busy(token, ids, start, end)
        return {c.staff_id: (busy[c.hours_calendar_id], busy[c.google_calendar_id]) for c in calendars}

    def cached_hours_and_busy_many(
        self,
        staff_by_org: Mapping[int, list[Staff]],
        day: date,
        cache: MutableMapping[tuple[str, date], list[Span]],
        lock: threading.Lock,
    ) -> tuple[dict[int, dict[int, tuple[list[Span], list[Span]]]], bool]:
        """Batch version of `hours_and_busy` using the process-level 60s occupancy cache.
        Returns `(org_id -> {staff_id -> (hours, busy)}, google_unavailable)` where `google_unavailable` is True only
        when Google Calendar failed for every uncached organization that had Google connected.
        Never used when creating a booking."""
        org_calendars: dict[int, list[StaffCalendar]] = {}
        spans: dict[str, list[Span]] = {}
        missing_by_org: dict[int, list[str]] = {}

        with lock:
            for org_id, members in staff_by_org.items():
                calendars = [m.calendar for m in members if m.calendar is not None]
                if not calendars:
                    continue
                org_calendars[org_id] = calendars
                missing: list[str] = []
                for cal in calendars:
                    for cal_id in (cal.hours_calendar_id, cal.google_calendar_id):
                        cached = cache.get((cal_id, day))
                        if cached is not None:
                            spans[cal_id] = cached
                        else:
                            missing.append(cal_id)
                if missing:
                    missing_by_org[org_id] = missing

        # Batch-load credentials only for orgs with cache misses (zero DB queries on 100% cache hit).
        attempted = 0
        succeeded = 0
        failed_unavailable = 0
        if missing_by_org:
            creds = {
                cred.organization_id: cred
                for cred in self.session.scalars(
                    select(Credential).where(
                        Credential.organization_id.in_(missing_by_org.keys()),
                        Credential.kind == "google",
                    )
                )
            }
            start = datetime.combine(day, time(), MINSK)
            end = start + timedelta(days=1)
            for org_id, missing in missing_by_org.items():
                cred = creds.get(org_id)
                if cred is None:
                    continue
                token = self.credentials.vault.open(cred.secret)["refresh_token"]
                attempted += 1
                try:
                    fetched: dict[str, list[Span]] = {}
                    for offset in range(0, len(missing), FREEBUSY_BATCH_SIZE):
                        batch = missing[offset : offset + FREEBUSY_BATCH_SIZE]
                        fetched.update(self.calendar.busy(token, batch, start, end))
                except InvalidCredential:
                    continue
                except CalendarUnavailable:
                    failed_unavailable += 1
                    continue
                succeeded += 1
                with lock:
                    for cal_id, value in fetched.items():
                        cache[(cal_id, day)] = value
                spans.update(fetched)

        result: dict[int, dict[int, tuple[list[Span], list[Span]]]] = {}
        for org_id, calendars in org_calendars.items():
            org_days = {
                cal.staff_id: (spans[cal.hours_calendar_id], spans[cal.google_calendar_id])
                for cal in calendars
                if cal.hours_calendar_id in spans and cal.google_calendar_id in spans
            }
            if org_days:
                result[org_id] = org_days

        google_unavailable = attempted > 0 and succeeded == 0 and failed_unavailable == attempted
        return result, google_unavailable

    def schedule(
        self, org_id: int, staff: list[Staff], start: datetime, end: datetime, native: set[int]
    ) -> tuple[dict[int, list[Span]], list[tuple[int, str, str, Span]]]:
        token = self._token(org_id)
        if token is None:
            return {}, []
        hours: dict[int, list[Span]] = {}
        events: list[tuple[int, str, str, Span]] = []
        for member in staff:
            calendar = member.calendar
            if calendar is None:
                continue
            try:
                if member.id not in native:
                    key = calendar.hours_calendar_id
                    hours[member.id] = self.calendar.busy(token, [key], start, end)[key]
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
