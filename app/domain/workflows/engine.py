import logging
from datetime import UTC, datetime
from typing import Any

from jinja2 import TemplateError
from pydantic import ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.domain.booking import RecordData
from app.domain.entities import Workflow, WorkflowRun, WorkflowRunStep, WorkflowVersion
from app.domain.errors import Conflict, DomainError
from app.domain.events import CalendarConflict, RecordCancelled, RecordDeclined, Tick
from app.domain.workflows.nodes import Fire, RunContext, Skip, Toolbox, Wait, utc_iso
from app.domain.workflows.registry import REGISTRY, TRIGGERS

log = logging.getLogger(__name__)

Steps = list[tuple[str, dict[str, Any]]]


def flatten(steps: list[dict[str, Any]], prefix: str = "") -> Steps:
    """`[a, if{then: [b]}, c]` → paths "0", "1", "1.then.0", "2": the order in which steps can run."""
    flat: Steps = []
    for n, step in enumerate(steps):
        path = f"{prefix}{n}"
        flat += [(path, step), *flatten(step.get("then", []), f"{path}.then.")]
    return flat


def following(steps: Steps, index: int, into_branch: bool) -> int:
    """The index of the next step; `len(steps)` ends the run. The end of a `then` branch ends the run too."""
    path, step = steps[index]
    if into_branch:
        return index + 1 if step.get("then") else len(steps)
    after = index + 1 + len(flatten(step.get("then", [])))
    scope = path[: path.rfind(".") + 1]
    return after if after < len(steps) and steps[after][0].startswith(scope) else len(steps)


def failure(error: Exception) -> str:
    if isinstance(error, DomainError):
        return str(error)
    if isinstance(error, TemplateError):
        return "Ошибка в тексте сообщения: проверьте переменные в фигурных скобках"
    if isinstance(error, ValidationError):
        return "Шаг настроен не полностью, проверьте его параметры"
    log.exception("Workflow step failed")
    return "Не удалось выполнить шаг, попробуйте повторить"


class WorkflowEngine:
    """Starts runs of published workflows from events and executes their steps. Knows nodes only via REGISTRY."""

    def __init__(self, session: Session, toolbox: Toolbox) -> None:
        self.session = session
        self.toolbox = toolbox

    def on_event(self, event: Any) -> None:
        if isinstance(event, Tick):
            self._resume_due(event.now)
        self._start(event)
        self.session.commit()

    def answer(self, event: Any) -> str | None:
        """Message triggers: runs the matching workflows now and returns the first «Ответ AI-администратора» reply."""
        runs = self._start(event)
        self.session.commit()
        replies = [step.output["reply"] for run in runs for step in run.steps if "reply" in (step.output or {})]
        return replies[0] if replies else None

    def test(self, version: WorkflowVersion) -> WorkflowRun:
        """Runs the version once on the trigger's sample data; client messages go to the owner."""
        run = self._insert(version, Fire(TRIGGERS[version.trigger_key].sample | {"test": True}))
        assert run is not None  # no dedupe key, so never a conflict
        self._execute(run)
        self.session.commit()
        return run

    def retry(self, run: WorkflowRun) -> None:
        """Re-runs a failed run from the failed step; the step is logged with the next attempt number."""
        if run.status != "failed":
            raise Conflict("Повторить можно только запуск, завершившийся ошибкой")
        run.status, run.finished_at = "running", None
        self._execute(run)
        self.session.commit()

    def _start(self, event: Any) -> list[WorkflowRun]:
        """Returns the runs it executed. An event without `org_id` (the `Tick`) concerns every organization."""
        org_id = getattr(event, "org_id", None)
        if isinstance(record := getattr(event, "record", None), RecordData) and not isinstance(event, CalendarConflict):
            self._skip_outdated(event.org_id, record, isinstance(event, RecordCancelled | RecordDeclined))
        keys = [key for key, trigger in TRIGGERS.items() if type(event) in trigger.events]
        query = (
            select(WorkflowVersion)
            .join(Workflow, Workflow.published_version_id == WorkflowVersion.id)
            .where(WorkflowVersion.trigger_key.in_(keys))
        )
        if org_id is not None:
            query = query.where(Workflow.organization_id == org_id)
        now = datetime.now(UTC)
        executed = []
        for version in self.session.scalars(query).all():
            trigger = TRIGGERS[version.trigger_key]()
            ctx = RunContext(self.session, version.workflow.organization, {}, now, self.toolbox)
            try:
                fires = trigger.match(ctx, event, trigger.params_schema.model_validate(version.trigger_params))
            except DomainError as error:  # one organization never stops the others
                log.warning("Trigger %s of workflow %s: %s", version.trigger_key, version.workflow_id, error)
                continue
            for fire in fires:
                if fire.at is not None and fire.at <= now:
                    continue  # e.g. a 24 h reminder for a record made an hour before the visit
                run = self._insert(version, fire)
                if run is not None and run.status == "running":
                    self._execute(run)
                    executed.append(run)
        return executed

    def _skip_outdated(self, org_id: int, record: RecordData, cancelled: bool) -> None:
        """Skips the waiting runs of a cancelled record or of a moved record's old time, freeing their dedupe keys."""
        org_versions = (
            select(WorkflowVersion.id)
            .join(Workflow, Workflow.id == WorkflowVersion.workflow_id)
            .where(Workflow.organization_id == org_id)
        )
        query = update(WorkflowRun).where(
            WorkflowRun.status == "waiting",
            WorkflowRun.trigger_data["record_id"].astext == str(record.id),
            WorkflowRun.workflow_version_id.in_(org_versions),
        )
        if not cancelled:
            query = query.where(WorkflowRun.trigger_data["starts_at"].astext != utc_iso(record.starts_at))
        self.session.execute(
            query.values(status="skipped", resume_at=None, dedupe_key=None, finished_at=func.now()),
            execution_options={"synchronize_session": "fetch"},
        )

    def _insert(self, version: WorkflowVersion, fire: Fire) -> WorkflowRun | None:
        """None when a run with the same dedupe key exists."""
        return self.session.scalar(
            insert(WorkflowRun)
            .values(
                workflow_version_id=version.id,
                trigger_data=fire.data,
                dedupe_key=fire.dedupe_key,
                status="running" if fire.at is None else "waiting",
                resume_at=fire.at,
            )
            .on_conflict_do_nothing(index_elements=["workflow_version_id", "dedupe_key"])
            .returning(WorkflowRun)
        )

    def _resume_due(self, now: datetime) -> None:
        due = self.session.scalars(
            select(WorkflowRun)
            .where(WorkflowRun.status == "waiting", WorkflowRun.resume_at <= now)
            .order_by(WorkflowRun.resume_at)
            .with_for_update(skip_locked=True)
        ).all()
        for run in due:
            trigger = TRIGGERS[run.version.trigger_key]()
            valid = run.workflow.published_version_id is not None and trigger.still_valid(
                self._context(run), run.trigger_data
            )
            run.resume_at = None
            if valid:
                run.status = "running"
                self._execute(run)
            else:
                run.status, run.finished_at = "skipped", datetime.now(UTC)

    def _context(self, run: WorkflowRun) -> RunContext:
        """Variables = org basics + trigger data + outputs of the steps that already succeeded."""
        org = run.workflow.organization
        links = self.toolbox.links
        variables: dict[str, Any] = {"org": {"name": org.name}, "booking_link": links.booking(org)} | run.trigger_data
        if "record_id" in run.trigger_data:
            variables["cancel_link"] = links.record(org, run.trigger_data["record_id"])
        for step in run.steps:
            if step.status == "success":
                variables |= step.output or {}
        marketing, test = TRIGGERS[run.version.trigger_key].marketing, run.trigger_data.get("test", False)
        return RunContext(self.session, org, variables, datetime.now(UTC), self.toolbox, marketing, test)

    def _execute(self, run: WorkflowRun) -> None:
        ctx = self._context(run)
        steps = flatten(run.version.steps)
        index = run.next_step
        while index < len(steps):
            path, step = steps[index]
            node = REGISTRY[step["key"]]()
            try:
                result = node.run(ctx, node.params_schema.model_validate(step.get("params", {})))
            except Exception as error:
                self._log(run, path, "failed", error=failure(error))
                run.status, run.next_step, run.finished_at = "failed", index, datetime.now(UTC)
                return
            if isinstance(result, Skip):
                self._log(run, path, "skipped", error=result.reason)
                index = following(steps, index, into_branch=False)
            elif isinstance(result, Wait):
                self._log(run, path, "success", {"resume_at": utc_iso(result.until)})
                run.status, run.resume_at, run.next_step = "waiting", result.until, following(steps, index, False)
                return
            else:
                self._log(run, path, "success", result)
                ctx.variables |= result
                index = following(steps, index, into_branch=bool(result.get("passed")))
        run.status, run.next_step, run.finished_at = "success", index, datetime.now(UTC)

    def _log(
        self, run: WorkflowRun, path: str, status: str, output: dict[str, Any] | None = None, error: str | None = None
    ) -> None:
        attempt = 1 + sum(step.step_path == path for step in run.steps)
        # the Python clock (not the transaction's now()) keeps the steps of one execution in order
        now = datetime.now(UTC)
        run.steps.append(
            WorkflowRunStep(step_path=path, attempt=attempt, status=status, output=output, error=error, at=now)
        )
        self.session.flush()
