"""Base class of PATCH request bodies."""
from __future__ import annotations

from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, model_validator


class PatchModel(BaseModel):
    """Partial update: a field that was not sent stays untouched.

    ``changes()`` returns only what the client actually sent (``exclude_unset``), which
    is how "not provided" differs from an explicit ``null``. ``null`` is accepted only
    for fields listed in ``nullable_fields``; an empty body or an unknown field is a 422.
    """

    model_config = ConfigDict(extra="forbid")
    nullable_fields: ClassVar[frozenset[str]] = frozenset()

    @model_validator(mode="after")
    def _validate_patch(self) -> PatchModel:
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided")
        for name in self.model_fields_set:
            if getattr(self, name) is None and name not in self.nullable_fields:
                raise ValueError(f"{name} cannot be null")
        return self

    def changes(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)
