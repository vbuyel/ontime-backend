from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.api.deps import CurrentOrg, EngineDep, WorkflowsDep
from app.api.schemas import RunDetailOut, WorkflowIn, WorkflowOut
from app.domain.entities import Workflow

router = APIRouter(prefix="/workflows")


def owned(workflow_id: int, org: CurrentOrg, workflows: WorkflowsDep) -> Workflow:
    return workflows.get(org, workflow_id)


OwnedWorkflow = Annotated[Workflow, Depends(owned)]


@router.get("")
def list_workflows(org: CurrentOrg, workflows: WorkflowsDep) -> list[WorkflowOut]:
    return [WorkflowOut.model_validate(workflow) for workflow in workflows.all(org)]


@router.post("", status_code=status.HTTP_201_CREATED)
def create(body: WorkflowIn, org: CurrentOrg, workflows: WorkflowsDep) -> WorkflowOut:
    return WorkflowOut.model_validate(workflows.create(org, **body.model_dump(exclude_none=True)))


@router.get("/{workflow_id}")
def get_workflow(workflow: OwnedWorkflow) -> WorkflowOut:
    return WorkflowOut.model_validate(workflow)


@router.put("/{workflow_id}")
def save(body: WorkflowIn, workflow: OwnedWorkflow, workflows: WorkflowsDep) -> WorkflowOut:
    """Autosaves the draft."""
    workflows.save(workflow, **body.model_dump(exclude_none=True))
    return WorkflowOut.model_validate(workflow)


@router.delete("/{workflow_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete(workflow: OwnedWorkflow, workflows: WorkflowsDep) -> None:
    workflows.delete(workflow)


@router.post("/{workflow_id}/publish")
def publish(workflow: OwnedWorkflow, workflows: WorkflowsDep) -> WorkflowOut:
    workflows.publish(workflow)
    return WorkflowOut.model_validate(workflow)


@router.post("/{workflow_id}/unpublish")
def unpublish(workflow: OwnedWorkflow, workflows: WorkflowsDep) -> WorkflowOut:
    workflows.unpublish(workflow)
    return WorkflowOut.model_validate(workflow)


@router.post("/{workflow_id}/test")
def test(workflow: OwnedWorkflow, engine: EngineDep) -> RunDetailOut:
    """Runs the draft once on sample data."""
    return RunDetailOut.model_validate(engine.test(workflow.latest))
