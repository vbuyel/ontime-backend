import logging
import re
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import any_, delete, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.domain._scheduling import ExportAction, RemoteState, plan_exports
from app.domain.entities import (
    CalendarEventEntry,
    ExternalBusySlot,
    Record,
    Staff,
    StaffCalendar,
    User,
    UserGoogleCredential,
    UserGoogleExport,
)
from app.domain.errors import Conflict, DomainError, NotFound, Unprocessable
from app.domain.ports import CalendarEvent, CredentialVault, OAuthConnector, PersonalCalendar
from app.domain.scheduling import plan_calendar_import
from app.domain.services.cabinet_access import CabinetAccess
from app.domain.services.calendar_sync import RECORD_EVENT

log = logging.getLogger(__name__)
EXPORT_ID = re.compile(r"ontimep[0-9a-f]{48}")


def remote_state(
    changes: dict[str, CalendarEvent | None], google_id: str, expected: CalendarEvent | None
) -> RemoteState:
    if google_id not in changes:
        return RemoteState.UNSEEN
    event = changes[google_id]
    if event is None:
        return RemoteState.DELETED
    return RemoteState.UNCHANGED if event == expected else RemoteState.MODIFIED


class PersonalCalendarService:
    def __init__(
        self, session: Session, connector: OAuthConnector, calendar: PersonalCalendar, vault: CredentialVault
    ) -> None:
        self.session = session
        self.connector = connector
        self.calendar = calendar
        self.vault = vault

    def connection(self, user_id: int, *, lock: bool = False) -> UserGoogleCredential | None:
        return self.session.get(UserGoogleCredential, user_id, with_for_update=lock)

    def connected(self, user_id: int) -> UserGoogleCredential:
        connection = self.connection(user_id, lock=True)
        if connection is None:
            raise NotFound("Google Календарь не подключён")
        return connection

    def _token(self, connection: UserGoogleCredential) -> str:
        return self.vault.open(connection.secret)["refresh_token"]

    def connect(self, user: User, code: str) -> None:
        self.session.execute(select(User.id).where(User.id == user.id).with_for_update()).scalar_one()
        email, data = self.connector.connect({"code": code})
        connection = self.connection(user.id, lock=True)
        previous = self._watch_info(connection) if connection is not None else None
        if connection is None:
            connection = UserGoogleCredential(user_id=user.id)
            self.session.add(connection)
        else:
            self._reset(connection)
        connection.email = email
        connection.secret = self.vault.seal(data)
        connection.calendar_id = "primary"
        connection.sync_enabled = True
        self._watch(connection)
        self._sync(connection, user)
        self._stop(previous)

    def settings(self, user: User, calendar_id: str | None, sync_enabled: bool | None) -> UserGoogleCredential:
        connection = self.connected(user.id)
        previous = self._watch_info(connection)
        changed = calendar_id is not None and calendar_id != connection.calendar_id
        if changed:
            master_calendar = self.session.scalar(
                select(StaffCalendar.staff_id)
                .where(
                    or_(StaffCalendar.google_calendar_id == calendar_id, StaffCalendar.hours_calendar_id == calendar_id)
                )
                .limit(1)
            )
            if master_calendar is not None:
                raise Unprocessable("Выберите личный календарь вместо календаря мастера")
            self._reset(connection)
            connection.calendar_id = calendar_id
        if sync_enabled is not None:
            connection.sync_enabled = sync_enabled
        if not connection.sync_enabled:
            connection.sync_token = None
            connection.last_synced_at = None
            connection.watch_channel_id = connection.watch_resource_id = connection.watch_expires_at = None
            self.session.execute(delete(ExternalBusySlot).where(ExternalBusySlot.user_id == user.id))
            self.session.commit()
            self._stop(previous)
        elif changed or connection.watch_channel_id is None:
            self._watch(connection)
            self._sync(connection, user)
            self._stop(previous)
        else:
            self.session.commit()
        return connection

    def disconnect(self, user_id: int) -> None:
        connection = self.connection(user_id, lock=True)
        if connection is not None:
            previous = self._watch_info(connection)
            self.session.delete(connection)
            self.session.commit()
            self._stop(previous)

    def sync(self, user: User) -> UserGoogleCredential:
        connection = self.connected(user.id)
        if not connection.sync_enabled:
            raise Conflict("Синхронизация Google Календаря отключена")
        self._sync(connection, user)
        return connection

    def on_push(self, channel_id: str, resource_id: str) -> bool:
        connection = self.session.scalar(
            select(UserGoogleCredential).where(UserGoogleCredential.watch_channel_id == channel_id).with_for_update()
        )
        if connection is None:
            return False
        if connection.watch_resource_id == resource_id and connection.sync_enabled:
            user = self.session.get_one(User, connection.user_id)
            if user.is_active and user.role in ("director", "manager"):
                self._sync(connection, user)
        return True

    def poll(self) -> None:
        users = self.session.scalars(
            select(UserGoogleCredential.user_id)
            .join(User, User.id == UserGoogleCredential.user_id)
            .where(UserGoogleCredential.sync_enabled, User.is_active, User.role.in_(("director", "manager")))
        ).all()
        for user_id in users:
            try:
                connection = self.connection(user_id, lock=True)
                if connection is None or not connection.sync_enabled:
                    self.session.rollback()
                    continue
                previous = None
                if connection.watch_expires_at is None or connection.watch_expires_at < datetime.now(UTC) + timedelta(
                    days=1
                ):
                    previous = self._watch_info(connection)
                    self._watch(connection)
                self._sync(connection, self.session.get_one(User, user_id))
                self._stop(previous)
            except Exception:
                self.session.rollback()
                log.exception("Personal Google Calendar sync failed for user %s", user_id)

    def _reset(self, connection: UserGoogleCredential) -> None:
        connection.sync_token = None
        connection.last_synced_at = None
        self.session.execute(delete(ExternalBusySlot).where(ExternalBusySlot.user_id == connection.user_id))
        self.session.execute(delete(UserGoogleExport).where(UserGoogleExport.user_id == connection.user_id))

    def _watch(self, connection: UserGoogleCredential) -> None:
        channel_id = str(uuid4())
        resource_id, expires_at = self.calendar.personal_watch(
            self._token(connection), connection.calendar_id, channel_id
        )
        connection.watch_channel_id = channel_id
        connection.watch_resource_id = resource_id
        connection.watch_expires_at = expires_at

    def _watch_info(self, connection: UserGoogleCredential) -> tuple[str, str, str] | None:
        if connection.watch_channel_id and connection.watch_resource_id:
            return self._token(connection), connection.watch_channel_id, connection.watch_resource_id
        return None

    def _stop(self, info: tuple[str, str, str] | None) -> None:
        if info is not None:
            try:
                self.calendar.stop_watch(*info)
            except DomainError:
                log.warning("Could not stop previous personal Google Calendar watch")

    def _sync(self, connection: UserGoogleCredential, user: User) -> None:
        token = self._token(connection)
        events, next_token, full = self.calendar.personal_changes(token, connection.calendar_id, connection.sync_token)
        self._import_busy(user.id, events, full=full)
        self._export(connection, user, token, events, full)
        connection.sync_token = next_token
        connection.last_synced_at = datetime.now(UTC)
        self.session.commit()

    def _import_busy(self, user_id: int, events: dict[str, CalendarEvent | None], *, full: bool) -> None:
        changes = {
            key: event
            for key, event in events.items()
            if not EXPORT_ID.fullmatch(key) and not RECORD_EVENT.fullmatch(key)
        }
        if not full and not changes:
            return

        scope = ExternalBusySlot.user_id == user_id
        key = ExternalBusySlot.google_event_id
        saved = select(key, ExternalBusySlot.starts_at, ExternalBusySlot.ends_at).where(scope)
        if not full:
            saved = saved.where(key == any_(list(changes)))
        plan = plan_calendar_import(changes, self.session.execute(saved), full=full)
        if removed := plan.remove:
            self.session.execute(delete(ExternalBusySlot).where(scope, key == any_(removed)))
        if writes := plan.write:
            new = insert(ExternalBusySlot)
            self.session.execute(
                new.on_conflict_do_update(
                    index_elements=["user_id", "google_event_id"],
                    set_={"starts_at": new.excluded.starts_at, "ends_at": new.excluded.ends_at},
                ),
                [
                    dict(user_id=user_id, google_event_id=event_id, starts_at=event.starts_at, ends_at=event.ends_at)
                    for event_id in writes
                    if (event := changes[event_id]) is not None
                ],
            )

    def _export(
        self,
        connection: UserGoogleCredential,
        user: User,
        token: str,
        changes: dict[str, CalendarEvent | None],
        full: bool,
    ) -> None:
        now = datetime.now(UTC)
        current = self._platform_events(user)
        saved = {
            entry.source_id: entry
            for entry in self.session.scalars(select(UserGoogleExport).where(UserGoogleExport.user_id == user.id))
        }
        calendar_id = connection.calendar_id
        fingerprints = {
            key: sha256(repr(event).encode()).hexdigest()
            for key, event in current.items()
            if key in saved or event.ends_at > now
        }
        actions = plan_exports(
            [(key, event.ends_at > now) for key, event in current.items()],
            [
                (
                    key,
                    entry.fingerprint == fingerprints.get(key),
                    remote_state(changes, entry.google_event_id, current.get(key)),
                )
                for key, entry in saved.items()
            ],
            full,
        )
        for key, action in actions:
            if action == ExportAction.REMOVE:
                self.calendar.delete(token, calendar_id, saved[key].google_event_id)
                self.session.delete(saved[key])
                continue
            if action == ExportAction.UPDATE:
                google_id = saved[key].google_event_id
            else:
                old_id = ""
                if action == ExportAction.REPLACE:
                    old_id = saved[key].google_event_id
                    self.calendar.delete(token, calendar_id, old_id)
                seed = f"{token}:{calendar_id}:{user.id}:{key}:{old_id}"
                google_id = f"ontimep{sha256(seed.encode()).hexdigest()[:48]}"
            entry = saved.get(key)
            self.calendar.put(token, calendar_id, google_id, current[key])
            if entry is None:
                entry = UserGoogleExport(user_id=user.id, source_id=key, google_event_id=google_id)
                self.session.add(entry)
            entry.google_event_id = google_id
            entry.fingerprint = fingerprints[key]

    def _platform_events(self, user: User) -> dict[str, CalendarEvent]:
        access = CabinetAccess(user, self.session)
        locations = access.location_ids()
        records = select(Record).join(Staff).where(Staff.organization_id == access.organization.id)
        meetings = (
            select(CalendarEventEntry)
            .join(User, CalendarEventEntry.author_id == User.id)
            .where(
                or_(User.id == access.organization.owner_id, User.member_organization_id == access.organization.id),
                or_(CalendarEventEntry.author_id == user.id, CalendarEventEntry.participants.any(User.id == user.id)),
            )
        )
        if user.role != "director":
            records = records.where(Record.location_id.in_(locations))
            meetings = meetings.where(
                or_(CalendarEventEntry.location_id.is_(None), CalendarEventEntry.location_id.in_(locations))
            )
        result = {
            f"booking:{record.id}": CalendarEvent("Запись On Time", record.starts_at, record.ends_at)
            for record in self.session.scalars(records)
        }
        result.update(
            {
                f"org_event:{event.id}": CalendarEvent(event.title, event.starts_at, event.ends_at)
                for event in self.session.scalars(meetings)
            }
        )
        return result
