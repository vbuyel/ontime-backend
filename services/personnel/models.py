"""Personnel domain models."""
from __future__ import annotations

from datetime import date, time
from typing import Annotated

from pydantic import AfterValidator, BaseModel, EmailStr, Field, model_validator

from services.shared.patch import PatchModel
from services.shared.types import UUIDStr

# Same rule as account e-mails (services.auth.passwords); not imported from there: import cycle.
MasterEmail = Annotated[EmailStr, AfterValidator(lambda value: value.strip().lower())]


class PersonnelCreate(BaseModel):
    organization_id: UUIDStr
    name: str = Field(min_length=1)
    # Optional; the master's own Google Calendar gets their bookings through it.
    email: MasterEmail | None = None
    service_ids: set[UUIDStr]
    work_start: time = time(9, 0)
    work_end: time = time(17, 0)

    @model_validator(mode="after")
    def _valid_range(self) -> PersonnelCreate:
        if self.work_start >= self.work_end:
            raise ValueError("work_start must be earlier than work_end")
        return self


class Personnel(PersonnelCreate):
    id: str
    bio: str = ""
    rating_avg: float = 0.0
    rating_count: int = 0


class PersonnelUpdate(PatchModel):
    """``PATCH /personnel/{id}``."""

    nullable_fields = frozenset({"email"})

    name: str | None = Field(default=None, min_length=1, max_length=200)
    bio: str | None = Field(default=None, max_length=2000)
    email: MasterEmail | None = None


class PersonnelServicesReplace(BaseModel):
    """``PUT /personnel/{id}/services``: the complete set of services the master performs."""

    service_ids: set[UUIDStr]


class WorkingHoursEntry(BaseModel):
    """One weekday of a weekly schedule (0 = Monday … 6 = Sunday)."""

    weekday: int = Field(ge=0, le=6)
    work_start: time
    work_end: time

    @model_validator(mode="after")
    def _valid_range(self) -> WorkingHoursEntry:
        if self.work_start >= self.work_end:
            raise ValueError("work_start must be earlier than work_end")
        return self


class WorkingHours(WorkingHoursEntry):
    id: str


class WorkingHoursReplace(BaseModel):
    """Whole weekly schedule; days that are absent are days off."""

    hours: list[WorkingHoursEntry] = Field(max_length=7)

    @model_validator(mode="after")
    def _unique_days(self) -> WorkingHoursReplace:
        days = [h.weekday for h in self.hours]
        if len(days) != len(set(days)):
            raise ValueError("Each weekday may appear only once")
        return self


class ScheduleExceptionCreate(BaseModel):
    """A day-specific override: the whole day off, or alternate hours."""

    day: date
    unavailable: bool = False
    work_start: time | None = None
    work_end: time | None = None

    @model_validator(mode="after")
    def _consistent(self) -> ScheduleExceptionCreate:
        if self.unavailable:
            if self.work_start is not None or self.work_end is not None:
                raise ValueError("work_start/work_end must be empty for an unavailable day")
        else:
            if self.work_start is None or self.work_end is None:
                raise ValueError("work_start and work_end are required for alternate hours")
            if self.work_start >= self.work_end:
                raise ValueError("work_start must be earlier than work_end")
        return self


class ScheduleException(ScheduleExceptionCreate):
    id: str
    personnel_id: str
