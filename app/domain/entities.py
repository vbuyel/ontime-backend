from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Interval,
    LargeBinary,
    MetaData,
    Numeric,
    SmallInteger,
    Table,
    Text,
    UniqueConstraint,
    column,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import CITEXT, JSONB, ExcludeConstraint
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.sql import ColumnElement

from app.domain.booking import ClientData, RecordData

Day = date  # for columns named `date`, which shadow the type in the class body
UserRole = Literal["director", "manager", "master"]
MediaKind = Literal["avatar", "post", "highlight"]


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_name)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {
        int: BigInteger,
        str: Text,
        datetime: DateTime(timezone=True),
    }


class Entity(Base):
    __abstract__ = True

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)


def created_at() -> Mapped[datetime]:
    return mapped_column(server_default=func.now())


class User(Entity):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(r"phone ~ '^\+375[0-9]{9}$'", "phone_format"),
        CheckConstraint("token_version >= 0", "token_version_non_negative"),
        CheckConstraint("role IN ('director', 'manager', 'master')", "role_known"),
        CheckConstraint("(role = 'director') = (member_organization_id IS NULL)", "role_membership"),
    )

    email: Mapped[str] = mapped_column(CITEXT, unique=True)
    password_hash: Mapped[str]
    first_name: Mapped[str]
    last_name: Mapped[str]
    phone: Mapped[str | None]
    role: Mapped[UserRole] = mapped_column(Text, server_default="director")
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))
    member_organization_id: Mapped[int | None] = mapped_column(
        ForeignKey("organizations.id", use_alter=True), index=True
    )
    token_version: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    deleted_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = created_at()

    owned_organization: Mapped["Organization | None"] = relationship(
        back_populates="owner", foreign_keys="Organization.owner_id"
    )
    member_organization: Mapped["Organization | None"] = relationship(foreign_keys=[member_organization_id])

    @property
    def organization(self) -> "Organization | None":
        if self.role == "director":
            return self.owned_organization
        return self.member_organization


class City(Entity):
    __tablename__ = "cities"

    name: Mapped[str] = mapped_column(unique=True)
    slug: Mapped[str] = mapped_column(unique=True)


class Category(Entity):
    __tablename__ = "categories"
    __table_args__ = (CheckConstraint("position >= 1", "position_positive"),)

    name: Mapped[str] = mapped_column(unique=True)
    slug: Mapped[str] = mapped_column(unique=True)
    position: Mapped[int] = mapped_column(SmallInteger)


class Organization(Entity):
    __tablename__ = "organizations"
    __table_args__ = (
        CheckConstraint("slug ~ '^[a-z0-9-]{3,40}$'", "slug_format"),
        CheckConstraint("unp ~ '^[0-9]{9}$'", "unp_format"),
        CheckConstraint("daily_broadcast_limit >= 0", "daily_broadcast_limit_non_negative"),
        CheckConstraint("address ~ '[^[:space:]]'", "address_not_blank"),
        CheckConstraint(r"phone ~ '^\+375[0-9]{9}$'", "phone_format"),
        CheckConstraint("char_length(description) <= 2000", "description_length"),
        CheckConstraint(
            "status IN ('draft', 'on_review', 'published', 'rejected', 'unpublished')",
            "status_known",
        ),
        Index(
            "ix_organizations_catalog_published",
            "published_at",
            postgresql_where=text("status = 'published' AND blocked_at IS NULL"),
        ),
    )

    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)
    city_id: Mapped[int | None] = mapped_column(ForeignKey("cities.id"))
    name: Mapped[str]
    slug: Mapped[str] = mapped_column(unique=True)
    unp: Mapped[str] = mapped_column(CHAR(9), unique=True)
    unp_verified: Mapped[bool] = mapped_column(server_default=text("false"))
    address: Mapped[str | None]
    phone: Mapped[str | None]
    description: Mapped[str] = mapped_column(server_default="")
    knowledge: Mapped[str] = mapped_column(server_default="")
    status: Mapped[str] = mapped_column(server_default="draft")
    published_at: Mapped[datetime | None]
    blocked_at: Mapped[datetime | None]
    owner_telegram_chat_id: Mapped[int | None]
    daily_broadcast_limit: Mapped[int] = mapped_column(Integer, server_default=text("300"))
    created_at: Mapped[datetime] = created_at()

    owner: Mapped[User] = relationship(back_populates="owned_organization", foreign_keys=[owner_id])
    city: Mapped[City | None] = relationship()
    organization_categories: Mapped[list["OrganizationCategory"]] = relationship(
        back_populates="organization", cascade="all, delete-orphan", passive_deletes=True
    )
    services: Mapped[list["Service"]] = relationship()
    staff: Mapped[list["Staff"]] = relationship()
    photos: Mapped[list["Photo"]] = relationship(
        back_populates="organization",
        order_by="Photo.position",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class OrganizationCategory(Base):
    __tablename__ = "organization_categories"
    __table_args__ = (
        Index(
            "uq_organization_categories_primary",
            "organization_id",
            unique=True,
            postgresql_where=text("is_primary"),
        ),
    )

    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"), primary_key=True)
    is_primary: Mapped[bool] = mapped_column(server_default=text("false"))

    organization: Mapped[Organization] = relationship(back_populates="organization_categories")
    category: Mapped[Category] = relationship()


class Photo(Entity):
    __tablename__ = "photos"
    __table_args__ = (
        CheckConstraint("position BETWEEN 0 AND 9", "position_range"),
        CheckConstraint("width > 0", "width_positive"),
        CheckConstraint("height > 0", "height_positive"),
        CheckConstraint("size_bytes > 0 AND size_bytes <= 5242880", "size_limit"),
        UniqueConstraint("organization_id", "position"),
    )

    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    storage_key: Mapped[str]
    position: Mapped[int] = mapped_column(SmallInteger)
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    size_bytes: Mapped[int] = mapped_column(Integer)

    organization: Mapped[Organization] = relationship(back_populates="photos")


class Location(Entity):
    __tablename__ = "locations"

    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    name: Mapped[str]
    address: Mapped[str | None]
    phone: Mapped[str | None]
    timezone: Mapped[str] = mapped_column(server_default="Europe/Minsk")
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))


manager_locations = Table(
    "manager_locations",
    Base.metadata,
    Column("manager_id", ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("location_id", ForeignKey("locations.id"), primary_key=True),
)


class MediaFile(Entity):
    __tablename__ = "media_files"
    __table_args__ = (
        CheckConstraint("kind IN ('avatar', 'post', 'highlight')", "kind_known"),
        CheckConstraint("width > 0 AND height > 0", "positive_dimensions"),
    )

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[MediaKind] = mapped_column(Text)
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)


class UserProfile(Base):
    __tablename__ = "user_profiles"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    username: Mapped[str | None]
    bio: Mapped[str | None]
    status_text: Mapped[str | None]
    avatar_media_id: Mapped[int | None] = mapped_column(ForeignKey("media_files.id"))
    contacts: Mapped[dict[str, str | None]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))


class ProfilePost(Entity):
    __tablename__ = "profile_posts"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"))
    caption: Mapped[str] = mapped_column(server_default="")
    created_at: Mapped[datetime] = created_at()

    media: Mapped[list[MediaFile]] = relationship(
        secondary="profile_post_media", order_by="profile_post_media.c.position", lazy="selectin", viewonly=True
    )


profile_post_media = Table(
    "profile_post_media",
    Base.metadata,
    Column("post_id", ForeignKey("profile_posts.id", ondelete="CASCADE"), primary_key=True),
    Column("media_id", ForeignKey("media_files.id"), primary_key=True),
    Column("position", Integer, nullable=False),
    UniqueConstraint("post_id", "position"),
)


class ProfileHighlight(Entity):
    __tablename__ = "profile_highlights"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str]
    cover_media_id: Mapped[int] = mapped_column(ForeignKey("media_files.id"))
    created_at: Mapped[datetime] = created_at()


highlight_posts = Table(
    "highlight_posts",
    Base.metadata,
    Column("highlight_id", ForeignKey("profile_highlights.id", ondelete="CASCADE"), primary_key=True),
    Column("post_id", ForeignKey("profile_posts.id", ondelete="CASCADE"), primary_key=True),
    Column("position", Integer, nullable=False),
    UniqueConstraint("highlight_id", "position"),
)


class Credential(Entity):
    """A connected account; `secret` is Fernet-encrypted JSON that never leaves the backend."""

    __tablename__ = "credentials"
    __table_args__ = (
        CheckConstraint("kind IN ('telegram_bot', 'google', 'smtp')", "kind_known"),
        UniqueConstraint("organization_id", "kind"),
        UniqueConstraint("kind", "external_id"),  # routes inbound webhooks to the organization
    )

    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"))
    kind: Mapped[str]
    external_id: Mapped[str]
    secret: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = created_at()


class Client(Entity):
    __tablename__ = "clients"
    __table_args__ = (
        CheckConstraint(r"phone ~ '^\+[0-9]{11,15}$'", "phone_format"),
        CheckConstraint("char_length(notes) <= 2000", "notes_length"),
        CheckConstraint("(deleted_at IS NULL) = (phone IS NOT NULL)", "phone_unless_deleted"),
        CheckConstraint("blocked_at IS NOT NULL OR block_reason IS NULL", "block_reason_requires_blocked"),
        CheckConstraint(
            "block_reason IS NULL OR (block_reason ~ '[^[:space:]]' AND char_length(block_reason) <= 500)",
            "block_reason_valid",
        ),
        UniqueConstraint("organization_id", "phone"),
        Index(
            "ix_clients_telegram_chat_id",
            "telegram_chat_id",
            postgresql_where=text("deleted_at IS NULL AND telegram_chat_id IS NOT NULL"),
        ),
    )

    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    phone: Mapped[str | None]
    name: Mapped[str]
    email: Mapped[str | None] = mapped_column(CITEXT)
    notes: Mapped[str] = mapped_column(server_default="")
    telegram_chat_id: Mapped[int | None]
    marketing_consent_at: Mapped[datetime | None]
    unsubscribed_at: Mapped[datetime | None]
    blocked_at: Mapped[datetime | None]
    block_reason: Mapped[str | None]
    deleted_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = created_at()

    tags: Mapped[list["ClientTag"]] = relationship(
        back_populates="client",
        order_by="ClientTag.tag",
        lazy="selectin",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    @property
    def tag_names(self) -> list[str]:
        return [item.tag for item in self.tags]

    @property
    def telegram_connected(self) -> bool:
        return self.telegram_chat_id is not None

    @property
    def is_blocked(self) -> bool:
        return self.blocked_at is not None


class ClientTag(Base):
    __tablename__ = "client_tags"
    __table_args__ = (
        CheckConstraint("char_length(tag) BETWEEN 1 AND 20", "tag_length"),
        CheckConstraint("tag = lower(btrim(tag))", "tag_normalized"),
        Index("ix_client_tags_tag_client_id", "tag", "client_id"),
    )

    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)
    tag: Mapped[str] = mapped_column(primary_key=True)

    client: Mapped[Client] = relationship(back_populates="tags")


class Service(Entity):
    __tablename__ = "services"
    __table_args__ = (
        CheckConstraint("duration_min > 0 AND duration_min % 5 = 0", "duration_step"),
        CheckConstraint("price >= 0", "price_non_negative"),
    )

    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"))
    title: Mapped[str]
    duration_min: Mapped[int] = mapped_column(Integer)
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))


staff_services = Table(
    "staff_services",
    Base.metadata,
    Column("staff_id", ForeignKey("staff.id", ondelete="CASCADE"), primary_key=True),
    Column("service_id", ForeignKey("services.id", ondelete="CASCADE"), primary_key=True),
)

staff_locations = Table(
    "staff_locations",
    Base.metadata,
    Column("staff_id", ForeignKey("staff.id", ondelete="CASCADE"), primary_key=True),
    Column("location_id", ForeignKey("locations.id"), primary_key=True),
)


class Staff(Entity):
    __tablename__ = "staff"

    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), unique=True)
    name: Mapped[str]
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))

    services: Mapped[list[Service]] = relationship(secondary=staff_services, lazy="selectin")
    calendar: Mapped["StaffCalendar | None"] = relationship(
        back_populates="staff", lazy="selectin", cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def service_ids(self) -> list[int]:
        return [service.id for service in self.services]

    @property
    def has_calendar(self) -> bool:
        return self.calendar is not None


class StaffCalendar(Base):
    """The master's two Google calendars: records (with the master's own busy events) and working hours."""

    __tablename__ = "staff_calendars"

    staff_id: Mapped[int] = mapped_column(ForeignKey("staff.id", ondelete="CASCADE"), primary_key=True)
    google_calendar_id: Mapped[str] = mapped_column(unique=True)
    hours_calendar_id: Mapped[str] = mapped_column(unique=True)
    sync_token: Mapped[str | None]
    watch_channel_id: Mapped[str | None]
    watch_expires_at: Mapped[datetime | None]

    staff: Mapped[Staff] = relationship(back_populates="calendar")


CONFIRM_SHARE = 0.9  # of the wait from booking to the visit the owner has to confirm a record


def confirmation_deadline(created_at: datetime, starts_at: datetime) -> datetime:
    return created_at + (starts_at - created_at) * CONFIRM_SHARE


class Record(Entity):
    """Shown as an event in the master's Google calendar; the exclusion constraint keeps one client per time. A new
    record holds its time until the owner confirms it (`confirmed_at`) or declines it, by `confirm_by` at the latest."""

    __tablename__ = "records"
    __table_args__ = (
        CheckConstraint("starts_at < ends_at", "time_order"),
        ExcludeConstraint(
            (column("staff_id"), "="),
            (text("tstzrange(starts_at, ends_at)"), "&&"),
            using="gist",
            name="ex_records_staff_overlap",
        ),
    )

    staff_id: Mapped[int] = mapped_column(ForeignKey("staff.id"))
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id"))
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"))
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"), index=True)
    starts_at: Mapped[datetime]
    ends_at: Mapped[datetime]
    created_at: Mapped[datetime] = created_at()
    confirmed_at: Mapped[datetime | None]
    platform_managed: Mapped[bool] = mapped_column(server_default=text("false"))
    conflict_ack: Mapped[str | None]

    staff: Mapped[Staff] = relationship()
    service: Mapped[Service] = relationship()
    client: Mapped[Client] = relationship()

    @hybrid_property
    def confirm_by(self) -> datetime:
        return confirmation_deadline(self.created_at, self.starts_at)

    @confirm_by.inplace.expression
    @classmethod
    def _confirm_by(cls) -> ColumnElement[datetime]:
        wait = (cls.starts_at - cls.created_at).self_group().op("*", return_type=Interval)(CONFIRM_SHARE)
        return cls.created_at + wait

    @property
    def event_id(self) -> str:
        """The id of its Google event (Google takes ids of a-v and 0-9 from the creator)."""
        return f"ontime{self.id}"

    def data(self) -> RecordData:
        client = ClientData(self.client.name, self.client.phone or "", self.client.email)
        return RecordData(
            self.id,
            self.starts_at,
            self.ends_at,
            self.staff_id,
            self.staff.name,
            self.service_id,
            self.service.title,
            client,
            None if self.confirmed_at else self.confirm_by,
        )


class CalendarShift(Entity):
    __tablename__ = "calendar_shifts"
    __table_args__ = (
        CheckConstraint("starts_at < ends_at", "time_order"),
        CheckConstraint("kind IN ('shift', 'block')", "kind_known"),
        ExcludeConstraint(
            (column("staff_id"), "="),
            (text("tstzrange(starts_at, ends_at)"), "&&"),
            where=text("kind = 'shift'"),
            using="gist",
            name="ex_calendar_shifts_staff_overlap",
        ),
    )

    staff_id: Mapped[int] = mapped_column(ForeignKey("staff.id", ondelete="CASCADE"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"), index=True)
    kind: Mapped[str]
    title: Mapped[str | None]
    starts_at: Mapped[datetime]
    ends_at: Mapped[datetime]


calendar_event_participants = Table(
    "calendar_event_participants",
    Base.metadata,
    Column("event_id", ForeignKey("calendar_events.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
)


class CalendarEventEntry(Entity):
    __tablename__ = "calendar_events"
    __table_args__ = (CheckConstraint("starts_at < ends_at", "time_order"),)

    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"), index=True)
    title: Mapped[str]
    description: Mapped[str | None]
    starts_at: Mapped[datetime]
    ends_at: Mapped[datetime]

    author: Mapped[User] = relationship()
    participants: Mapped[list[User]] = relationship(secondary=calendar_event_participants, lazy="selectin")


class UserGoogleCredential(Base):
    __tablename__ = "user_google_credentials"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    email: Mapped[str]
    secret: Mapped[bytes] = mapped_column(LargeBinary)
    calendar_id: Mapped[str] = mapped_column(server_default="primary")
    sync_enabled: Mapped[bool] = mapped_column(server_default=text("true"))
    last_synced_at: Mapped[datetime | None]
    sync_token: Mapped[str | None]
    watch_channel_id: Mapped[str | None] = mapped_column(unique=True)
    watch_expires_at: Mapped[datetime | None]
    watch_resource_id: Mapped[str | None]


class ExternalBusySlot(Entity):
    __tablename__ = "external_busy_slots"
    __table_args__ = (
        CheckConstraint("starts_at < ends_at", "time_order"),
        UniqueConstraint("user_id", "google_event_id"),
    )

    user_id: Mapped[int] = mapped_column(ForeignKey("user_google_credentials.user_id", ondelete="CASCADE"))
    google_event_id: Mapped[str]
    starts_at: Mapped[datetime]
    ends_at: Mapped[datetime]


class UserGoogleExport(Base):
    __tablename__ = "user_google_exports"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_google_credentials.user_id", ondelete="CASCADE"), primary_key=True
    )
    source_id: Mapped[str] = mapped_column(primary_key=True)
    google_event_id: Mapped[str] = mapped_column(unique=True)
    fingerprint: Mapped[str]


class WaitlistEntry(Entity):
    __tablename__ = "waitlist_entries"
    __table_args__ = (CheckConstraint("time_from < time_to", "time_order"),)

    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"))
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id", ondelete="CASCADE"))
    staff_id: Mapped[int | None] = mapped_column(ForeignKey("staff.id", ondelete="CASCADE"))
    date: Mapped[Day]
    time_from: Mapped[time]
    time_to: Mapped[time]
    created_at: Mapped[datetime] = created_at()
    closed_at: Mapped[datetime | None]

    client: Mapped[Client] = relationship()


class CallbackRequest(Entity):
    __tablename__ = "callback_requests"

    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"))
    phone: Mapped[str]
    name: Mapped[str | None]
    note: Mapped[str]
    created_at: Mapped[datetime] = created_at()
    done_at: Mapped[datetime | None]


class AiSession(Entity):
    __tablename__ = "ai_sessions"
    __table_args__ = (
        CheckConstraint("channel IN ('voice', 'phone')", "channel_kind"),
        CheckConstraint("seconds >= 0", "seconds_non_negative"),
    )

    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"))
    channel: Mapped[str]
    started_at: Mapped[datetime]
    seconds: Mapped[int] = mapped_column(Integer, server_default=text("0"))


class Workflow(Entity):
    __tablename__ = "workflows"
    __table_args__ = (
        UniqueConstraint("organization_id", "template_key"),
        # the published version must belong to this workflow
        ForeignKeyConstraint(
            ["published_version_id", "id"],
            ["workflow_versions.id", "workflow_versions.workflow_id"],
            use_alter=True,
            deferrable=True,
            initially="DEFERRED",
        ),
    )

    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"))
    name: Mapped[str]
    template_key: Mapped[str | None]
    published_version_id: Mapped[int | None]
    created_at: Mapped[datetime] = created_at()

    organization: Mapped[Organization] = relationship()
    versions: Mapped[list["WorkflowVersion"]] = relationship(
        back_populates="workflow",
        foreign_keys="WorkflowVersion.workflow_id",
        order_by="WorkflowVersion.id",
        lazy="selectin",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    @property
    def latest(self) -> "WorkflowVersion":
        """The draft if there is one, otherwise the published version."""
        return self.versions[-1]


class WorkflowVersion(Entity):
    """The draft is the newest version newer than the published one."""

    __tablename__ = "workflow_versions"
    __table_args__ = (UniqueConstraint("id", "workflow_id"),)

    workflow_id: Mapped[int] = mapped_column(ForeignKey("workflows.id", ondelete="CASCADE"))
    trigger_key: Mapped[str]
    trigger_params: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'"))
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created_at()

    workflow: Mapped[Workflow] = relationship(back_populates="versions", foreign_keys=[workflow_id])


class WorkflowRun(Entity):
    __tablename__ = "workflow_runs"
    __table_args__ = (
        CheckConstraint("status IN ('waiting', 'running', 'success', 'failed', 'skipped')", "status_known"),
        CheckConstraint("(status = 'waiting') = (resume_at IS NOT NULL)", "waiting_has_resume_at"),
        CheckConstraint("next_step >= 0", "next_step_non_negative"),
        UniqueConstraint("workflow_version_id", "dedupe_key"),
        Index(None, "resume_at", postgresql_where=text("status = 'waiting'")),
        Index(
            "ix_workflow_runs_record_id",
            text("(trigger_data->>'record_id')"),
            postgresql_where=text("status = 'waiting'"),
        ),
    )

    workflow_version_id: Mapped[int] = mapped_column(ForeignKey("workflow_versions.id", ondelete="CASCADE"))
    trigger_data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    dedupe_key: Mapped[str | None]
    status: Mapped[str]
    next_step: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    resume_at: Mapped[datetime | None]
    started_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]

    version: Mapped[WorkflowVersion] = relationship()
    steps: Mapped[list["WorkflowRunStep"]] = relationship(
        order_by=lambda: [WorkflowRunStep.at, WorkflowRunStep.attempt], passive_deletes=True
    )

    @property
    def workflow(self) -> Workflow:
        return self.version.workflow


class WorkflowRunStep(Base):
    __tablename__ = "workflow_run_steps"
    __table_args__ = (
        CheckConstraint("status IN ('success', 'failed', 'skipped')", "status_known"),
        CheckConstraint("attempt >= 1", "attempt_positive"),
    )

    run_id: Mapped[int] = mapped_column(ForeignKey("workflow_runs.id", ondelete="CASCADE"), primary_key=True)
    step_path: Mapped[str] = mapped_column(primary_key=True)  # "2" or "1.then.0"
    attempt: Mapped[int] = mapped_column(SmallInteger, primary_key=True, server_default=text("1"))
    status: Mapped[str]
    output: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None]
    at: Mapped[datetime] = mapped_column(server_default=func.now())


class Review(Entity):
    __tablename__ = "reviews"
    __table_args__ = (
        CheckConstraint("rating BETWEEN 1 AND 5", "rating_range"),
        CheckConstraint("char_length(text) BETWEEN 1 AND 1000", "text_length"),
        CheckConstraint("text ~ '[^[:space:]]'", "text_not_blank"),
        CheckConstraint("status IN ('pending', 'published', 'rejected', 'blocked')", "status_known"),
        CheckConstraint("block_reason IS NULL OR char_length(block_reason) BETWEEN 1 AND 500", "block_reason_length"),
        CheckConstraint(
            "complaint_reason IS NULL OR char_length(complaint_reason) BETWEEN 1 AND 500",
            "complaint_reason_length",
        ),
        Index(
            "ix_reviews_org_published",
            "organization_id",
            "published_at",
            postgresql_where=text("status = 'published'"),
        ),
        Index("ix_reviews_org_client_created", "organization_id", "client_id", "created_at"),
    )

    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    record_id: Mapped[int | None] = mapped_column(ForeignKey("records.id", ondelete="SET NULL"), unique=True)
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"))
    rating: Mapped[int] = mapped_column(SmallInteger)
    text: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    block_reason: Mapped[str | None]
    complaint_reason: Mapped[str | None]
    complaint_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = created_at()
    published_at: Mapped[datetime | None]

    client: Mapped[Client | None] = relationship()
    reply: Mapped["ReviewReply | None"] = relationship(
        back_populates="review",
        uselist=False,
        lazy="selectin",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class ReviewReply(Base):
    __tablename__ = "review_replies"
    __table_args__ = (
        CheckConstraint("char_length(text) BETWEEN 1 AND 1000", "text_length"),
        CheckConstraint("text ~ '[^[:space:]]'", "text_not_blank"),
    )

    review_id: Mapped[int] = mapped_column(ForeignKey("reviews.id", ondelete="CASCADE"), primary_key=True)
    text: Mapped[str]
    created_at: Mapped[datetime] = created_at()

    review: Mapped[Review] = relationship(back_populates="reply")
