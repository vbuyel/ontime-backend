"""SQLAlchemy declarative base for all ORM mapped classes."""
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Common declarative base class for all PostgreSQL table models."""
    pass
