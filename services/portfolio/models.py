"""Portfolio request / response models."""
from __future__ import annotations

from pydantic import BaseModel, Field


class PortfolioConfirm(BaseModel):
    storage_key: str = Field(min_length=1, max_length=500)
    description: str = Field(default="", max_length=500)


class PortfolioPatch(BaseModel):
    description: str | None = Field(default=None, max_length=500)
    position: int | None = Field(default=None, ge=0)


class UploadRequest(BaseModel):
    content_type: str = "image/jpeg"


class PortfolioItem(BaseModel):
    id: str
    position: int
    description: str
    url: str
