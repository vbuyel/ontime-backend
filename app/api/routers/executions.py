from fastapi import APIRouter

from app.api.deps import CurrentOrg, EngineDep, WorkflowsDep
from app.api.schemas import RunDetailOut, RunOut, RunStatus

router = APIRouter(prefix="/executions")


@router.get("")
def list_runs(
    org: CurrentOrg, workflows: WorkflowsDep, workflow_id: int | None = None, status: RunStatus | None = None
) -> list[RunOut]:
    return [RunOut.model_validate(run) for run in workflows.runs(org, workflow_id, status)]


@router.get("/{run_id}")
def get_run(run_id: int, org: CurrentOrg, workflows: WorkflowsDep) -> RunDetailOut:
    return RunDetailOut.model_validate(workflows.run(org, run_id))


@router.post("/{run_id}/retry")
def retry(run_id: int, org: CurrentOrg, workflows: WorkflowsDep, engine: EngineDep) -> RunDetailOut:
    run = workflows.run(org, run_id)
    engine.retry(run)
    return RunDetailOut.model_validate(run)
