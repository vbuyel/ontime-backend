from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.api.cabinet_schemas import Id
from app.domain.entities import UserRole


class Contacts(BaseModel):
    phone: str | None = Field(default=None, max_length=100)
    email: EmailStr | None = None
    telegram: str | None = Field(default=None, max_length=100)
    whatsapp: str | None = Field(default=None, max_length=100)
    instagram: str | None = Field(default=None, max_length=100)
    website: str | None = Field(default=None, max_length=1000)
    work_address: str | None = Field(default=None, max_length=500)


class ProfilePatch(BaseModel):
    username: str | None = Field(default=None, max_length=80)
    bio: str | None = Field(default=None, max_length=3000)
    status_text: str | None = Field(default=None, max_length=200)
    avatar_media_id: Id | None = None
    contacts: Contacts | None = None


class ProfileLocation(BaseModel):
    id: int
    name: str
    address: str | None


class ProfileCounters(BaseModel):
    locations_count: int
    staff_count: int
    records_month: int
    posts_count: int
    rating: float | None = None


class ProfileOut(BaseModel):
    user_id: int
    role: UserRole
    username: str | None
    full_name: str
    avatar_url: str | None
    bio: str | None
    status_text: str | None
    location_ids: list[int]
    locations: list[ProfileLocation]
    counters: ProfileCounters
    contacts: Contacts
    can_edit: bool


class MediaOut(BaseModel):
    media_id: int
    url: str
    mime_type: Literal["image/webp"] = "image/webp"
    width: int
    height: int


class PostIn(BaseModel):
    media_ids: list[Id] = Field(min_length=1, max_length=10)
    caption: str = Field(default="", max_length=3000)
    location_id: Id | None = None


class PostPatch(BaseModel):
    caption: str | None = Field(default=None, max_length=3000)
    location_id: Id | None = None

    @field_validator("caption")
    @classmethod
    def caption_can_be_empty(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("Укажите подпись")
        return value


class PostOut(BaseModel):
    id: int
    user_id: int
    location_id: int | None
    caption: str
    created_at: datetime
    media: list[MediaOut]


class PostsPage(BaseModel):
    items: list[PostOut]
    next_cursor: int | None


class HighlightIn(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    cover_media_id: Id
    post_ids: list[Id] = Field(min_length=1, max_length=50)


class HighlightOut(BaseModel):
    id: int
    title: str
    cover_url: str
    post_ids: list[int]
    created_at: datetime
