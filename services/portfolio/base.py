"""Portfolio service contract (abstract base class)."""
from __future__ import annotations

from abc import abstractmethod
from typing import TYPE_CHECKING, Any

from services.shared.base_event_handler import EventHandlingService

if TYPE_CHECKING:
    from services.portfolio.models import PortfolioConfirm, PortfolioItem, PortfolioPatch


class AbstractPortfolioService(EventHandlingService):
    """Portfolio use cases. Implemented by ``services.portfolio.service.PortfolioService``."""

    @abstractmethod
    def upload_url(self, personnel_id: str, content_type: str) -> dict[str, Any]:
        ...

    @abstractmethod
    def confirm(self, personnel_id: str, data: PortfolioConfirm) -> PortfolioItem:
        ...

    @abstractmethod
    def list_items(self, personnel_id: str) -> list[PortfolioItem]:
        ...

    @abstractmethod
    def update(self, personnel_id: str, item_id: str, data: PortfolioPatch) -> PortfolioItem:
        ...

    @abstractmethod
    def delete(self, personnel_id: str, item_id: str) -> None:
        ...
