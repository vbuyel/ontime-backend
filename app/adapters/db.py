from collections.abc import Iterator
from typing import Any

from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.domain.entities import Base

engine = create_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(engine, expire_on_commit=False)


def get_session() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session


class Repository[T: Base]:
    def __init__(self, session: Session, model: type[T]) -> None:
        self.session = session
        self.model = model

    def get(self, id: Any) -> T | None:
        return self.session.get(self.model, id)

    def add(self, entity: T) -> T:
        self.session.add(entity)
        self.session.flush()
        return entity

    def delete(self, entity: T) -> None:
        self.session.delete(entity)
        self.session.flush()

    def list_by(self, **filters: Any) -> list[T]:
        query = select(self.model).filter_by(**filters).order_by(*inspect(self.model).primary_key)
        return list(self.session.scalars(query))
