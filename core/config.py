"""Centralised application configuration.

All environment access goes through the ``settings`` singleton. The application
refuses to start when required values (``DATABASE_URL``, ``SECRET_KEY``) are
missing or invalid.
"""
from __future__ import annotations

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

    # How long a freshly created ``held`` booking blocks its slot (minutes).
    booking_hold_ttl_minutes: int = Field(default=15, ge=1)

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

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [o.strip() for o in value.split(",") if o.strip()]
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


settings = Settings()  # type: ignore[call-arg]  # values come from the environment
