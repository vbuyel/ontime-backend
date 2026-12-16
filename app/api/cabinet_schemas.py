from decimal import Decimal
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, StringConstraints, field_validator


def known_timezone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ValueError, ZoneInfoNotFoundError) as error:
        raise ValueError("Неизвестный часовой пояс") from error
    return value


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Timezone = Annotated[Name, AfterValidator(known_timezone)]
Id = Annotated[int, Field(gt=0, le=2**63 - 1)]


class LocationIn(BaseModel):
    name: Name
    address: Name | None = None
    phone: Name | None = None
    timezone: Timezone = "Europe/Minsk"


class LocationPatch(BaseModel):
    name: Name | None = None
    address: Name | None = None
    phone: Name | None = None
    timezone: Timezone | None = None

    @field_validator("name", "timezone")
    @classmethod
    def reject_null(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("Укажите значение")
        return value


class LocationOut(LocationIn):
    model_config = ConfigDict(from_attributes=True)

    id: int


class LocationsIn(BaseModel):
    location_ids: set[Id]


class ManagerLocationsIn(LocationsIn):
    location_ids: set[Id] = Field(min_length=1)


class ManagerIn(ManagerLocationsIn):
    email: EmailStr
    first_name: Name
    last_name: Name
    password: str = Field(min_length=8)

    @field_validator("password")
    @classmethod
    def password_fits_bcrypt(cls, value: str) -> str:
        if len(value.encode()) > 72:
            raise ValueError("Пароль слишком длинный")
        return value


class ManagerPatch(BaseModel):
    email: EmailStr | None = None
    first_name: Name | None = None
    last_name: Name | None = None
    is_active: bool | None = None

    @field_validator("email", "first_name", "last_name", "is_active")
    @classmethod
    def reject_null(cls, value: str | bool | None) -> str | bool:
        if value is None:
            raise ValueError("Укажите значение")
        return value


class ManagerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    first_name: str
    last_name: str
    is_active: bool
    location_ids: list[int]


class ManagerStatistics(BaseModel):
    records_month: int
    revenue_month: Decimal


class ManagerListOut(ManagerOut):
    statistics: ManagerStatistics
