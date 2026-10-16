"""Raised by the AI repository when a generation quota is used up."""
from __future__ import annotations


class QuotaExceeded(Exception):
    """A per-scope (``daily`` / ``monthly``) generation quota is used up."""

    def __init__(self, scope: str) -> None:
        super().__init__(scope)
        self.scope = scope
