"""Keyset pagination shared by the repositories (see ``services.pagination``)."""
from __future__ import annotations

from typing import Any

from sqlalchemy import Select, and_, or_
from sqlalchemy.orm import InstrumentedAttribute, Session
from sqlalchemy.sql.elements import ColumnElement

from services.pagination import clamp_limit, decode_cursor, encode_cursor


class Keyset:
    """The sort key ``(column, id)`` of a paginated query, ascending or descending.

    The cursor carries the last row's ``(column, id)``; the next page starts after it.
    """

    def __init__(
        self,
        column: InstrumentedAttribute[Any],
        id_column: InstrumentedAttribute[Any],
        *,
        descending: bool = False,
    ) -> None:
        self._column = column
        self._id = id_column
        self._descending = descending

    def page(
        self, session: Session, stmt: Select, cursor: str | None, limit: int, *,
        entities: bool = True,
    ) -> tuple[list[Any], str | None]:
        """Run *stmt* for one page. ``entities=False`` returns whole result rows (tuples)."""
        size = clamp_limit(limit)
        if cursor:
            stmt = stmt.where(self._after(cursor))
        stmt = stmt.order_by(*self._order()).limit(size + 1)
        result = session.execute(stmt)
        rows = list(result.scalars().all() if entities else result.all())
        if len(rows) <= size:
            return rows, None
        items = rows[:size]
        last = items[-1] if entities else items[-1][0]
        return items, encode_cursor(getattr(last, self._column.key), last.id)

    def _after(self, cursor: str) -> ColumnElement[bool]:
        value, row_id = decode_cursor(cursor)
        if self._descending:
            return or_(self._column < value, and_(self._column == value, self._id < row_id))
        return or_(self._column > value, and_(self._column == value, self._id > row_id))

    def _order(self) -> tuple[Any, Any]:
        if self._descending:
            return self._column.desc(), self._id.desc()
        return self._column.asc(), self._id.asc()
