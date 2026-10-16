"""Root of the typed values that repositories return (instead of ``dict``)."""
from __future__ import annotations

import dataclasses
import uuid
from typing import Any, Self


class BaseRecord:
    """Immutable row snapshot handed from a repository to the domain layer.

    Subclasses are ``@dataclass(frozen=True, kw_only=True)``; the domain reads
    attributes, so a typo is a type error instead of a ``KeyError`` at runtime.
    """

    def to_dict(self) -> dict[str, Any]:
        """Field values as a plain ``dict`` (for building API models)."""
        return dataclasses.asdict(self)  # type: ignore[call-overload]

    def to_api_dict(self) -> dict[str, Any]:
        """Field values with UUIDs as strings — ready for an API model.

        API models ignore the fields they do not declare, so a mapper only has to
        add or rename what differs.
        """
        return {
            key: str(value) if isinstance(value, uuid.UUID) else value
            for key, value in self.to_dict().items()
        }

    def replace(self, **changes: Any) -> Self:
        """A copy with *changes* applied (records are immutable)."""
        return dataclasses.replace(self, **changes)  # type: ignore[type-var]

