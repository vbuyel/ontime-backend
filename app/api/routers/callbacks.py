from datetime import UTC, datetime

from fastapi import APIRouter, status

from app.adapters.db import Repository
from app.api.deps import CurrentOrg, SessionDep
from app.api.schemas import CallbackOut
from app.domain.entities import CallbackRequest
from app.domain.errors import NotFound

router = APIRouter(prefix="/callbacks")


@router.get("")
def open_callbacks(org: CurrentOrg, session: SessionDep) -> list[CallbackOut]:
    requests = Repository(session, CallbackRequest).list_by(organization_id=org.id, done_at=None)
    return [CallbackOut.model_validate(request) for request in requests]


@router.post("/{callback_id}/done", status_code=status.HTTP_204_NO_CONTENT)
def done(callback_id: int, org: CurrentOrg, session: SessionDep) -> None:
    request = Repository(session, CallbackRequest).get(callback_id)
    if request is None or request.organization_id != org.id:
        raise NotFound("Заявка на звонок не найдена")
    request.done_at = datetime.now(UTC)
    session.commit()
