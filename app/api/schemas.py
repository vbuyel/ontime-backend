from datetime import date, datetime, time
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, EmailStr, Field, StringConstraints, field_validator
from pydantic import AwareDatetime, BaseModel, ConfigDict, EmailStr, Field, StringConstraints, model_validator
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

NonBlankName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
BelarusPhone = Annotated[str, Field(pattern=r"^\+375[0-9]{9}$")]


class SignupIn(BaseModel):
    org_name: str = Field(min_length=1)
    unp: str
    address: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    phone: str = Field(pattern=r"^\+375[0-9]{9}$")
    last_name: str = Field(min_length=1)
    first_name: str = Field(min_length=1)
    email: EmailStr
    password: str = Field(min_length=8)


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class ResetRequestIn(BaseModel):
    email: EmailStr


class ResetIn(BaseModel):
    token: str
    password: str = Field(min_length=8)


class ChangeRequestIn(BaseModel):
    current_password: str
    email: EmailStr | None = None
    password: str | None = Field(None, min_length=8)


class ChangeConfirmIn(BaseModel):
    token: str


class CompanyOut(BaseModel):
    name: str
    address: str


class OrgOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    slug: str
    unp: str
    unp_verified: bool
    address: str | None
    phone: str | None
    description: str
    knowledge: str
    daily_broadcast_limit: int


class MeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    email: str
    first_name: str
    last_name: str
    phone: str | None = None
    organization: OrgOut | None = None


class ClientSignupIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=72)
    first_name: NonBlankName
    last_name: NonBlankName
    phone: BelarusPhone

    @field_validator("password")
    @classmethod
    def password_fits_bcrypt(cls, value: str) -> str:
        if len(value.encode()) > 72:
            raise ValueError("password exceeds 72 bytes")
        return value


class ClientAccountPatch(BaseModel):
    first_name: NonBlankName | None = None
    last_name: NonBlankName | None = None
    phone: BelarusPhone | None = None

    @model_validator(mode="after")
    def reject_explicit_nulls(self) -> "ClientAccountPatch":
        for field in self.model_fields_set:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class ClientAccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    first_name: str
    last_name: str
    phone: str | None
    created_at: datetime


class OrgPatch(BaseModel):
    name: str | None = Field(None, min_length=1)
    slug: str | None = Field(None, pattern=r"^[a-z0-9-]{3,40}$")
    address: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] | None = None
    phone: str | None = Field(None, pattern=r"^\+375[0-9]{9}$")
    description: str | None = Field(None, max_length=2000)
    knowledge: str | None = None
    daily_broadcast_limit: int | None = Field(None, ge=0)


class ServiceIn(BaseModel):
    title: str = Field(min_length=1)
    duration_min: int = Field(gt=0, multiple_of=5)
    price: Decimal = Field(ge=0, max_digits=10, decimal_places=2)
    is_active: bool = True


class ServiceOut(ServiceIn):
    model_config = ConfigDict(from_attributes=True)

    id: int


class StaffIn(BaseModel):
    name: str = Field(min_length=1)
    is_active: bool = True


class StaffOut(StaffIn):
    """`has_calendar`: OnTime created the master's Google calendars."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    service_ids: list[int]
    has_calendar: bool


class PublicStaffOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class SlotOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    staff_id: int
    starts_at: datetime


class CityOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    slug: str


class PublicCategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    slug: str
    is_primary: bool


class PhotoOut(BaseModel):
    id: int
    url: str
    position: int
    width: int
    height: int


class PublicCardStaffOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    service_ids: list[int]


class PublicOrgOut(BaseModel):
    name: str
    slug: str
    description: str
    address: str | None
    phone: str | None
    city: CityOut | None
    categories: list[PublicCategoryOut]
    photos: list[PhotoOut]
    services: list[ServiceOut]
    staff: list[PublicCardStaffOut]
    rating: float | None
    reviews_count: int
    ai_voice: bool
    telegram_bot_url: str | None = None


class ReviewReplyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    text: str
    created_at: datetime


class PublicReviewOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    rating: int
    text: str
    author_name: str
    created_at: datetime
    published_at: datetime | None
    reply: ReviewReplyOut | None


class ReviewsPageOut(BaseModel):
    items: list[PublicReviewOut]
    total: int
    page: int
    limit: int
    pages: int


class BookingIn(BaseModel):
    service_id: int
    staff_id: int
    starts_at: AwareDatetime
    name: str = Field(min_length=1)
    phone: str = Field(pattern=r"^\+375[0-9]{9}$")
    email: EmailStr | None = None
    marketing: bool = False


class WaitlistIn(BaseModel):
    service_id: int
    staff_id: int | None = None  # any master
    date: date
    time_from: time
    time_to: time
    name: str = Field(min_length=1)
    phone: str = Field(pattern=r"^\+375[0-9]{9}$")
    email: EmailStr | None = None


class TelegramLinkOut(BaseModel):
    """Offers Telegram notifications to a client who has not linked it yet."""

    telegram_link: str | None
    telegram_linked: bool = False


class ClientTelegramLinkOut(BaseModel):
    """Deep link for binding a client's Telegram chat."""

    url: str
    telegram_linked: bool


class ClientTelegramOut(BaseModel):
    """Telegram linking status and deep link for a client in the owner cabinet."""

    client_id: int
    telegram_linked: bool
    url: str | None


class BookedOut(BaseModel):
    token: str


class MoveIn(BaseModel):
    starts_at: AwareDatetime


class PublicBookingOut(BaseModel):
    """`service_id` and `staff_id` let the page offer other times of the same master."""

    slug: str
    service: str
    service_id: int
    staff: str
    staff_id: int
    starts_at: datetime
    ends_at: datetime
    telegram_link: str | None
    telegram_linked: bool = False
    confirm_by: datetime | None  # set while the organization has not confirmed the record yet


ReviewStatus = Literal["pending", "published", "rejected", "blocked"]
ReviewText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class ReviewIn(BaseModel):
    rating: int = Field(ge=1, le=5)
    text: ReviewText


class ReviewPatch(BaseModel):
    rating: int | None = Field(None, ge=1, le=5)
    text: ReviewText | None = None


class ClientReviewOut(BaseModel):
    id: int
    rating: int
    text: str
    status: ReviewStatus
    can_edit: bool
    created_at: datetime
    published_at: datetime | None


class PublicReviewOut(BaseModel):
    id: int
    author_name: str
    rating: int
    text: str
    created_at: datetime
    published_at: datetime | None


class PublicReviewsOut(BaseModel):
    total: int
    average_rating: float | None
    page: int
    page_size: int
    items: list[PublicReviewOut]


class PendingRecordOut(BaseModel):
    """A new record in the cabinet's «Заявки»."""

    id: int
    starts_at: datetime
    confirm_by: datetime
    service: str
    staff: str
    client_id: int
    client_name: str
    client_phone: str | None


class LinkOut(BaseModel):
    url: str


class UnsubscribedOut(BaseModel):
    org_name: str


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ChatIn(BaseModel):
    history: list[ChatTurn]
    text: str = Field(min_length=1)


class ChatOut(BaseModel):
    reply: str
    history: list[ChatTurn]


class CallbackOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str | None
    phone: str
    note: str
    created_at: datetime


class ClientOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    phone: str
    email: str | None
    created_at: datetime
    blocked_at: datetime | None
    block_reason: str | None
    is_blocked: bool


class BlockClientIn(BaseModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None


class CredentialOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    kind: str
    external_id: str
    created_at: datetime


class TelegramBotIn(BaseModel):
    token: str = Field(pattern=r"^[0-9]+:[A-Za-z0-9_-]+$")


class SmtpIn(BaseModel):
    host: str = Field(min_length=1)
    port: int = Field(587, gt=0, lt=65536)
    user: str = Field(min_length=1)
    password: str = Field(min_length=1)


CREDENTIAL_FORMS: dict[str, type[BaseModel]] = {"telegram_bot": TelegramBotIn, "smtp": SmtpIn}


class NodeOut(BaseModel):
    key: str
    title: str
    kind: str
    params_schema: dict[str, Any]
    outputs: list[str]
    credential: str | None


class StepIn(BaseModel):
    key: str
    params: dict[str, Any] = {}
    then: list["StepIn"] | None = None  # only for «Условие»


class WorkflowIn(BaseModel):
    name: str = Field(min_length=1)
    trigger_key: str
    trigger_params: dict[str, Any] = {}
    steps: list[StepIn] = []


class VersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    trigger_key: str
    trigger_params: dict[str, Any]
    steps: list[dict[str, Any]]


class WorkflowOut(BaseModel):
    """`latest.id != published_version_id` means there are unpublished changes."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    template_key: str | None
    published_version_id: int | None
    latest: VersionOut


class WorkflowRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


RunStatus = Literal["waiting", "running", "success", "failed", "skipped"]


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    workflow: WorkflowRef
    status: RunStatus
    started_at: datetime
    finished_at: datetime | None
    resume_at: datetime | None


class RunStepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    step_path: str
    attempt: int
    status: str
    output: dict[str, Any] | None
    error: str | None
    at: datetime


class RunDetailOut(RunOut):
    version: VersionOut  # maps step paths to nodes
    trigger_data: dict[str, Any]
    steps: list[RunStepOut]


class ShareIn(BaseModel):
    email: EmailStr


class MasterLoadOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    staff_id: int
    name: str
    records: int
    booked_min: int
    working_min: int | None
    load: int | None


class AnalyticsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    starts_at: datetime
    ends_at: datetime
    records: int
    revenue: Decimal
    new_clients: int
    load: int | None
    staff: list[MasterLoadOut]


class MarketCityOut(BaseModel):
ReviewStatus = Literal["pending", "published", "rejected", "blocked"]


class ReviewReplyIn(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]

    @field_validator("text")
    @classmethod
    def no_nul_bytes(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL bytes are not allowed")
        return value


class ReviewReplyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    review_id: int
    text: str
    created_at: datetime


class ReviewOut(BaseModel):
    id: int
    rating: int
    text: str
    status: ReviewStatus
    author_name: str
    created_at: datetime
    published_at: datetime | None
    reply: ReviewReplyOut | None
class ErrorOut(BaseModel):
    detail: str


class MarketCategoryOut(BaseModel):
class CityOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    slug: str
    name: str


class MarketCategoryOut(BaseModel):
class CategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    slug: str
    name: str
    position: int


class MarketBusinessCategoryOut(BaseModel):


class MarketCityOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    slug: str
    name: str


class MarketServiceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    duration_min: int
    price: Decimal


class MarketStaffOut(BaseModel):
class BusinessCategoryOut(CategoryOut):
    is_primary: bool


class MarketBusinessOut(BaseModel):
    slug: str
    name: str
    description: str
    city: CityOut | None
    address: str | None
    categories: list[BusinessCategoryOut]
    min_price: Decimal | None
    services_count: int
    nearest_slot: datetime | None


class MarketSearchOut(BaseModel):
    items: list[MarketBusinessOut]
    total: int
    page: int
    limit: int
    has_more: bool
    date_filter_applied: bool
ClientRecordStatus = Literal["pending", "confirmed", "done"]


class ClientRecordOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    starts_at: datetime
    ends_at: datetime
    service_id: int
    service: str
    staff_id: int
    staff: str
    price: Decimal
    status: ClientRecordStatus
    confirmed_at: datetime | None
    confirm_by: datetime | None


class ClientSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    slug: str
    description: str
    address: str | None
    city: MarketCityOut | None
    categories: list[MarketBusinessCategoryOut]
    min_price: Decimal | None
    rating: float | None
    reviews_count: int
    cover_url: str | None
    nearest_slot: datetime | None
    is_promoted: bool
    published_at: datetime | None
    service_ids: list[int]


class MarketBusinessCardOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    slug: str
    name: str
    city: MarketCityOut
    address: str
    description: str
    cover_photo: str
    categories: list[MarketCategoryOut]
    rating: float | None
    reviews_count: int
    min_price: Decimal
    services_preview: list[MarketServiceOut]
    next_slot_at: datetime | None
    is_promoted: bool
    is_mock: bool


class MarketBusinessDetailOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    slug: str
    name: str
    city: MarketCityOut
    address: str
    description: str
    cover_photo: str
    photos: list[str]
    categories: list[MarketCategoryOut]
    rating: float | None
    reviews_count: int
    min_price: Decimal
    services: list[MarketServiceOut]
    staff: list[MarketStaffOut]
    next_slot_at: datetime | None
    is_promoted: bool
    published_at: datetime
    is_mock: bool


class MarketSearchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    items: list[MarketBusinessOut]
    items: list[MarketBusinessCardOut]
    total: int
    page: int
    limit: int
    has_more: bool
    date_filter_applied: bool
    is_mock: bool
    phone: str | None
    email: str | None
    telegram_connected: bool
    marketing_consent_at: datetime | None
    unsubscribed_at: datetime | None
    blocked_at: datetime | None
    deleted_at: datetime | None
    tags: list[str]
    visits_count: int
    revenue: Decimal
    last_visit_at: datetime | None
    created_at: datetime


class ClientCardOut(ClientSummaryOut):
    notes: str
    records: list[ClientRecordOut]


class ClientPatch(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)] | None = None
    phone: str | None = Field(None, pattern=r"^\+375[0-9]{9}$")
    email: EmailStr | None = None
    notes: str | None = Field(None, max_length=2000)

    @model_validator(mode="after")
    def reject_null_required_fields(self) -> "ClientPatch":
        for field in ("name", "phone", "notes"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class ClientTagIn(BaseModel):
    tag: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)]


class ClientTagsOut(BaseModel):
    tags: list[str]
