from datetime import datetime
from typing import Annotated, ClassVar, Literal, Self

from pydantic import AwareDatetime, BaseModel, EmailStr, Field, model_validator

from app.api.cabinet_schemas import Id, Name

CalendarType = Literal["booking", "shift", "block", "org_event", "google_busy"]
ShiftKind = Literal["shift", "block"]
Phone = Annotated[str, Field(pattern=r"^\+[0-9]{11,15}$")]


class DateRange(BaseModel):
    starts_at: AwareDatetime
    ends_at: AwareDatetime


class CalendarSummary(BaseModel):
    bookings_count: int
    free_slots_count: int
    load_pct: int
    conflicts_count: int


class EventOut(BaseModel):
    id: str
    entity_id: int | None
    type: CalendarType
    source: Literal["platform", "google"] = "platform"
    color: str
    title: str
    starts_at: datetime
    ends_at: datetime
    location_id: int | None = None
    staff_id: int | None = None
    status: str
    has_conflict: bool = False
    can_edit: bool = False
    meta: dict[str, int | str | list[int] | None] = Field(default_factory=dict)


class CalendarOut(BaseModel):
    range: DateRange
    summary: CalendarSummary
    events: list[EventOut]


class CalendarSlot(BaseModel):
    staff_id: int
    location_id: int
    starts_at: datetime


class CalendarBookingIn(BaseModel):
    staff_id: Id
    location_id: Id
    service_id: Id
    starts_at: AwareDatetime
    client_name: Name
    client_phone: Phone
    client_email: EmailStr | None = None


class MoveBookingIn(BaseModel):
    starts_at: AwareDatetime
    staff_id: Id | None = None
    location_id: Id | None = None


class KeepPlatformIn(BaseModel):
    action: Literal["keep_platform"]


class MoveConflictIn(MoveBookingIn):
    action: Literal["move_booking"]


ConflictIn = Annotated[KeepPlatformIn | MoveConflictIn, Field(discriminator="action")]


class ShiftIn(DateRange):
    kind: ShiftKind = "shift"
    staff_id: Id
    location_id: Id
    title: Name | None = None


class RequiredPatch(BaseModel):
    nullable: ClassVar[frozenset[str]] = frozenset()

    @model_validator(mode="after")
    def check_fields(self) -> Self:
        for field in self.model_fields_set - self.nullable:
            if getattr(self, field) is None:
                raise ValueError(f"Поле {field} обязательно")
        return self


class ShiftPatch(RequiredPatch):
    nullable = frozenset({"title"})

    kind: ShiftKind | None = None
    staff_id: Id | None = None
    location_id: Id | None = None
    title: Name | None = None
    starts_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None


class EventIn(DateRange):
    title: Name
    description: str | None = None
    location_id: Id | None = None
    participant_ids: set[Id] = Field(default_factory=set)


class EventPatch(RequiredPatch):
    nullable = frozenset({"description", "location_id"})

    title: Name | None = None
    description: str | None = None
    location_id: Id | None = None
    participant_ids: set[Id] | None = None
    starts_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None


class GoogleStatus(BaseModel):
    connected: bool
    email: str | None = None
    calendar_id: str | None = None
    sync_enabled: bool = False
    last_synced_at: datetime | None = None


class GoogleSettingsPatch(RequiredPatch):
    calendar_id: Annotated[Name, Field(max_length=1024, pattern=r"^[^/\\?#%]+$")] | None = None
    sync_enabled: bool | None = None
