from datetime import datetime, timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import delete, exists, select
from sqlalchemy.orm import Session

from app.domain._workflow import WorkflowPlan
from app.domain.entities import Organization, Workflow, WorkflowRun, WorkflowVersion
from app.domain.errors import DomainError, NotFound
from app.domain.workflows.nodes import Node
from app.domain.workflows.registry import REGISTRY, TRIGGERS
from app.domain.workflows.templates import TEMPLATES

RUNS_KEPT = timedelta(days=30)


class WorkflowService:
    """Workflow definitions (draft, publish) and their run history. Running them is the engine's job."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def all(self, org: Organization) -> list[Workflow]:
        return list(self.session.scalars(select(Workflow).filter_by(organization_id=org.id).order_by(Workflow.id)))

    def get(self, org: Organization, workflow_id: int) -> Workflow:
        workflow = self.session.get(Workflow, workflow_id)
        if workflow is None or workflow.organization_id != org.id:
            raise NotFound("Сценарий не найден")
        return workflow

    def create(
        self, org: Organization, name: str, trigger_key: str, trigger_params: dict[str, Any], steps: list[Any]
    ) -> Workflow:
        workflow = self._add(org, name, trigger_key, trigger_params, steps)
        self.session.commit()
        return workflow

    def save(
        self, workflow: Workflow, name: str, trigger_key: str, trigger_params: dict[str, Any], steps: list[Any]
    ) -> None:
        """Autosaves the draft. The published version never changes: the first edit after publishing makes a new one."""
        self._check(trigger_key, trigger_params, steps)
        workflow.name = name
        draft = workflow.latest
        if draft.id == workflow.published_version_id:
            draft = WorkflowVersion()
            workflow.versions.append(draft)
        draft.trigger_key, draft.trigger_params, draft.steps = trigger_key, trigger_params, steps
        self.session.commit()

    def publish(self, workflow: Workflow) -> None:
        version = workflow.latest
        self._check(version.trigger_key, version.trigger_params, version.steps, complete=True)
        workflow.published_version_id = version.id
        self.session.commit()

    def unpublish(self, workflow: Workflow) -> None:
        """Its waiting runs are skipped when they come due."""
        workflow.published_version_id = None
        self.session.commit()

    def delete(self, workflow: Workflow) -> None:
        self.session.delete(workflow)
        self.session.commit()

    def published(self, org: Organization, trigger_key: str) -> bool:
        """Whether a published workflow starts on this trigger."""
        return bool(
            self.session.scalar(
                select(
                    exists()
                    .where(Workflow.organization_id == org.id, Workflow.published_version_id == WorkflowVersion.id)
                    .where(WorkflowVersion.trigger_key == trigger_key)
                )
            )
        )

    def install_templates(self, org: Organization) -> None:
        for key, template in TEMPLATES.items():
            workflow = self._add(org, template.name, template.trigger_key, template.trigger_params, template.steps)
            workflow.template_key = key
            if template.published:
                workflow.published_version_id = workflow.latest.id

    def runs(self, org: Organization, workflow_id: int | None, status: str | None) -> list[WorkflowRun]:
        query = (
            select(WorkflowRun)
            .join(WorkflowVersion)
            .join(Workflow, Workflow.id == WorkflowVersion.workflow_id)
            .where(Workflow.organization_id == org.id)
            .order_by(WorkflowRun.id.desc())
            .limit(200)
        )
        if workflow_id is not None:
            query = query.where(Workflow.id == workflow_id)
        if status is not None:
            query = query.where(WorkflowRun.status == status)
        return list(self.session.scalars(query))

    def run(self, org: Organization, run_id: int) -> WorkflowRun:
        run = self.session.get(WorkflowRun, run_id)
        if run is None or run.workflow.organization_id != org.id:
            raise NotFound("Запуск не найден")
        return run

    def purge(self, now: datetime) -> None:
        """Run history is kept for 30 days; runs still waiting are kept until they finish."""
        self.session.execute(
            delete(WorkflowRun).where(WorkflowRun.started_at < now - RUNS_KEPT, WorkflowRun.status != "waiting")
        )
        self.session.commit()

    def _add(
        self, org: Organization, name: str, trigger_key: str, trigger_params: dict[str, Any], steps: list[Any]
    ) -> Workflow:
        self._check(trigger_key, trigger_params, steps)
        version = WorkflowVersion(trigger_key=trigger_key, trigger_params=trigger_params, steps=steps)
        workflow = Workflow(organization_id=org.id, name=name, versions=[version])
        self.session.add(workflow)
        self.session.flush()
        return workflow

    def _check(
        self, trigger_key: str, trigger_params: dict[str, Any], steps: list[Any], complete: bool = False
    ) -> None:
        """Every node must exist. To publish, every node's parameters must be filled in too."""
        if trigger_key not in TRIGGERS:
            raise DomainError("Выберите триггер сценария")
        nodes: list[tuple[type[Node], dict[str, Any]]] = [(TRIGGERS[trigger_key], trigger_params)]
        for _, step in WorkflowPlan(steps):
            node = REGISTRY.get(step["key"])
            if node is None or node.kind == "trigger":
                raise DomainError("В сценарии есть неизвестный шаг")
            nodes.append((node, step.get("params", {})))
        for node, params in nodes if complete else []:
            try:
                node.params_schema.model_validate(params)
            except ValidationError as error:
                raise DomainError(f"Заполните параметры шага «{node.title}»") from error
