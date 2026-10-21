from fastapi import APIRouter, Depends

from app.api.deps import current_org
from app.api.schemas import NodeOut
from app.domain.workflows.registry import REGISTRY

router = APIRouter(prefix="/nodes", dependencies=[Depends(current_org)])


@router.get("")
def list_nodes() -> list[NodeOut]:
    return [
        NodeOut(
            key=node.key,
            title=node.title,
            kind=node.kind,
            params_schema=node.params_schema.model_json_schema(),
            outputs=node.outputs,
            credential=node.credential,
        )
        for node in REGISTRY.values()
    ]
