from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError

from app.adapters.db import Repository
from app.api.deps import SessionDep
from app.domain.entities import Entity
from app.domain.errors import Conflict, NotFound

type Scope = dict[str, int]


def no_hook() -> None:
    return None


def crud_router[T: Entity](
    model: type[T],
    schema_in: type[BaseModel],
    schema_out: type[BaseModel],
    prefix: str,
    scope: Callable[..., Scope],
    on_create: Callable[..., Callable[[T], None] | None] = no_hook,
) -> APIRouter:
    """List/create/update/delete `model` rows whose columns match the `scope` dependency (e.g. organization_id).
    `on_create` is a dependency returning what to do with a new row after it is committed."""
    router = APIRouter(prefix=prefix)
    ScopeDep = Annotated[Scope, Depends(scope)]

    def owned(repository: Repository[T], scope: Scope, id: int) -> T:
        entity = repository.get(id)
        if entity is None or any(getattr(entity, column) != value for column, value in scope.items()):
            raise NotFound
        return entity

    @router.get("", response_model=list[schema_out])
    def list_all(session: SessionDep, scope: ScopeDep) -> list[T]:
        return Repository(session, model).list_by(**scope)

    @router.post("", response_model=schema_out, status_code=status.HTTP_201_CREATED)
    def create(
        body: schema_in,
        session: SessionDep,
        scope: ScopeDep,
        hook: Annotated[Callable[[T], None] | None, Depends(on_create)],
    ) -> T:
        entity = Repository(session, model).add(model(**body.model_dump(), **scope))
        session.commit()
        if hook is not None:
            hook(entity)
        return entity

    @router.put("/{id}", response_model=schema_out)
    def update(id: int, body: schema_in, session: SessionDep, scope: ScopeDep) -> T:
        entity = owned(Repository(session, model), scope, id)
        for field, value in body.model_dump().items():
            setattr(entity, field, value)
        session.commit()
        return entity

    @router.delete("/{id}", status_code=status.HTTP_204_NO_CONTENT)
    def delete(id: int, session: SessionDep, scope: ScopeDep) -> None:
        repository = Repository(session, model)
        try:
            repository.delete(owned(repository, scope, id))
            session.commit()
        except IntegrityError:
            session.rollback()
            raise Conflict("Нельзя удалить: есть связанные записи. Отключите вместо удаления") from None

    return router
