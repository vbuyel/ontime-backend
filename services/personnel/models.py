"""Personnel domain models."""
from __future__ import annotations

from datetime import time

from pydantic import BaseModel, Field


class PersonnelCreate(BaseModel):
    organization_id: str
    name: str = Field(min_length=1)
    service_ids: set[str]
    work_start: time = time(9, 0)
    work_end: time = time(17, 0)


class Personnel(PersonnelCreate):
    id: str
