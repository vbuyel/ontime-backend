"""AI studio request / response models."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, model_validator

from .elements import ELEMENTS, Element

# FLUX.2 takes four input images in all: the client's photo plus three references.
MAX_REFERENCES = 3
MIN_PROMPT = 3


class ReferenceInput(BaseModel):
    """An extra photo and exactly which elements of it to take: nothing else is copied."""

    storage_key: Annotated[str, StringConstraints(max_length=500)]
    take: list[Element] = Field(min_length=1, max_length=len(ELEMENTS))

    @model_validator(mode="after")
    def _unique(self) -> ReferenceInput:
        self.take = list(dict.fromkeys(self.take))
        return self


class GenerationCreate(BaseModel):
    # Optional when a reference says what to take from it (see ``_check_request``).
    prompt: str = Field(default="", max_length=1000)
    service_id: str | None = None
    # Without a photo the request is plain text-to-image.
    source_storage_key: str | None = Field(default=None, max_length=500)
    # Extra photos to take one element each from; the client's photo stays the base.
    references: list[ReferenceInput] = Field(default_factory=list, max_length=MAX_REFERENCES)
    # What the words are about, when the client knows: lets the rest of the photo be locked.
    elements: list[Element] = Field(default_factory=list, max_length=len(ELEMENTS))
    # Required when a photo is used (biometric data).
    consent_photo_processing: bool = False

    @model_validator(mode="after")
    def _check_request(self) -> GenerationCreate:
        if not self.references and len(self.prompt.strip()) < MIN_PROMPT:
            raise ValueError(f"Describe the look in at least {MIN_PROMPT} characters")
        if not self.source_storage_key and (self.references or self.elements):
            raise ValueError("Reference photos and elements need your own photo")
        self.elements = list(dict.fromkeys(self.elements))
        return self


class Generation(BaseModel):
    id: str
    status: str
    prompt: str
    result_url: str | None = None
    error: str | None = None
    created_at: datetime
