"""Centralised application configuration.

All environment access goes through the ``settings`` singleton. The application
refuses to start when required values (``DATABASE_URL``, ``SECRET_KEY``) are
missing or invalid.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    database_url: str
    secret_key: str = Field(min_length=32)  # no default: startup fails without it
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7
    invitation_expire_hours: int = 72

    # Admin confirmation window: now + (start - now) * this ratio.
    # The other 10% is a buffer before the visit. 0.9 → 90 minutes when the
    # visit is 100 minutes away.
    booking_confirmation_ratio: float = Field(default=0.9, gt=0, le=1)

    # Background worker (outbox relay, e-mail queue, scheduled jobs).
    worker_poll_interval_seconds: float = Field(default=2.0, gt=0)
    outbox_batch_size: int = Field(default=100, ge=1)
    outbox_max_attempts: int = Field(default=8, ge=1)  # then dead-letter
    outbox_retention_days: int = Field(default=30, ge=1)
    email_batch_size: int = Field(default=20, ge=1)
    email_max_attempts: int = Field(default=8, ge=1)  # then status 'failed'

    # Rate limiting. "memory://" counts per worker process -> run a single worker
    # or point this at Redis (e.g. "redis://redis:6379/0") in production.
    rate_limit_enabled: bool = True
    rate_limit_storage_uri: str = "memory://"
    rate_limit_default: str = "100/minute"

    # Comma-separated in the environment; never "*" by default.
    cors_origins: Annotated[list[str], NoDecode] = []
    frontend_url: str = "http://localhost:3000"

    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = "noreply@ontime.app"
    smtp_use_tls: bool = False
    smtp_use_ssl: bool = False
    smtp_timeout: int = 10

    # --- Phase 5: payments / billing (Stripe) ---
    # Empty keys disable the integration: billing then runs in local trial mode
    # and every Stripe call fails with 503.
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    # Organization subscription: $15 base + $3 per master + $0.50 per service.
    # All three Stripe prices are required before a subscription is created.
    stripe_org_base_price_id: str = ""
    stripe_org_personnel_price_id: str = ""
    stripe_org_service_price_id: str = ""
    stripe_ai_price_id: str = ""  # optional customer "AI Result" subscription (29.99 BYN / month)
    platform_fee_rate: Decimal = Decimal("0.035")
    # Client fee per booking = max(floor, rate × price), in the service currency.
    # The rule is 0.99 BYN, or 3.5% when that percent is greater than 0.99.
    platform_fee_floor: Decimal = Decimal("0.99")
    org_base_amount: Decimal = Decimal("15.00")
    org_personnel_amount: Decimal = Decimal("3.00")
    org_service_amount: Decimal = Decimal("0.50")
    # What the app shows for the customer "AI Result" subscription. The charge itself is
    # whatever STRIPE_AI_PRICE_ID defines — keep the two in step.
    ai_result_amount: Decimal = Decimal("29.99")
    ai_result_currency: str = Field(default="BYN", min_length=3, max_length=3)
    subscription_trial_days: int = Field(default=14, ge=0)
    overdue_deletion_days: int = Field(default=28, ge=1)

    # --- Google Calendar ---
    # Fernet key (urlsafe base64, 32 bytes). Several keys, comma separated, enable
    # rotation: the first encrypts, all of them decrypt.
    token_encryption_key: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/api/v1/integrations/google/callback"

    # --- Messengers ---
    telegram_bot_token: str = ""
    telegram_bot_username: str = ""  # without "@"; builds the https://t.me/<name>?start= link
    telegram_webhook_secret: str = ""
    telegram_admin_chat_id: str = ""  # the one platform-wide support chat

    # --- Object storage (S3-compatible; MinIO locally) ---
    s3_endpoint_url: str = ""
    s3_region: str = "us-east-1"
    s3_bucket: str = "ontime-media"
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_public_base_url: str = ""  # CDN / bucket URL used to build public links
    upload_max_bytes: int = Field(default=10 * 1024 * 1024, ge=1)
    upload_url_ttl_seconds: int = Field(default=600, ge=60)

    # --- AI Result ---
    # auto | cloudflare | openai. "auto" chains every configured provider: Cloudflare -> OpenAI.
    # Everything runs through hosted APIs; there is no self-hosted model.
    ai_provider: str = "auto"
    openai_api_key: str = ""
    # Chat model for the Telegram assistant when OpenAI is the text provider.
    openai_text_model: str = "gpt-4o-mini"
    # Cloudflare Workers AI (free allowance 10,000 neurons/day; FLUX.2 klein 4B edits photos).
    cloudflare_account_id: str = ""
    cloudflare_api_token: str = ""
    cloudflare_image_model: str = "@cf/black-forest-labs/flux-2-klein-4b"
    cloudflare_image_size: int = Field(default=1024, ge=256, le=2048)
    # Chat model that turns the client's few words into an English edit instruction
    # (services/ai/rewriter.py). Empty disables the rewrite; the words then go as typed.
    cloudflare_text_model: str = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
    # Account-wide cap per UTC day for the free allowance (0 = unlimited).
    ai_global_daily_limit: int = Field(default=0, ge=0)
    # Development only: unlocks paid features without Stripe (AI Camera, bookings,
    # org subscription guards). Ignored when APP_ENV=production.
    development_mode: bool = False
    # Restoring the untouched parts of a photo needs a RegionParser (services/ai/guard.py).
    # None is configured today, so the result is returned as drawn; set true to fail the job
    # instead of returning an unguarded photo.
    ai_guard_required: bool = False
    ai_image_model: str = "gpt-image-1"
    ai_monthly_quota: int = Field(default=70, ge=0)  # A.15
    ai_daily_quota: int = Field(default=10, ge=0)

    @field_validator("ai_provider")
    @classmethod
    def _known_provider(cls, value: str) -> str:
        if value.lower() == "local":
            raise ValueError("AI_PROVIDER=local was removed: use auto, cloudflare or openai")
        if value.lower() not in {"auto", "cloudflare", "openai"}:
            raise ValueError("AI_PROVIDER must be auto, cloudflare or openai")
        return value

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [o.strip() for o in value.split(",") if o.strip()]
        return value

    @field_validator("telegram_webhook_secret")
    @classmethod
    def _strong_webhook_secret(cls, value: str) -> str:
        # Empty disables the webhook (it fails closed). A set value is the only thing that
        # authenticates Telegram's calls, so it must not be guessable.
        if value and len(value) < 32:
            raise ValueError("TELEGRAM_WEBHOOK_SECRET must be at least 32 characters")
        return value

    @field_validator("cors_origins")
    @classmethod
    def _forbid_wildcard(cls, value: list[str]) -> list[str]:
        if "*" in value:
            raise ValueError("CORS_ORIGINS must list explicit origins; '*' is not allowed")
        return value

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def is_development_mode(self) -> bool:
        """True only when DEVELOPMENT_MODE is on and APP_ENV is not production."""
        return self.development_mode and not self.is_production


settings = Settings()  # type: ignore[call-arg]  # values come from the environment
