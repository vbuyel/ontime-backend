import pytest
from psycopg.errors import CheckViolation, ForeignKeyViolation
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.adapters.db import Repository
from app.domain.entities import Organization, Workflow, WorkflowRun, WorkflowVersion


def make_version(session: Session, org: Organization, name: str = "Напоминание") -> WorkflowVersion:
    workflow = Repository(session, Workflow).add(Workflow(organization_id=org.id, name=name))
    return Repository(session, WorkflowVersion).add(
        WorkflowVersion(workflow_id=workflow.id, trigger_key="record_created", steps=[])
    )


def test_waiting_run_without_resume_at_is_rejected(session: Session, org: Organization) -> None:
    version = make_version(session, org)
    run = WorkflowRun(workflow_version_id=version.id, trigger_data={}, status="waiting")
    with pytest.raises(IntegrityError) as error:
        Repository(session, WorkflowRun).add(run)
    assert isinstance(error.value.orig, CheckViolation)


def test_published_version_must_belong_to_the_workflow(session: Session, org: Organization) -> None:
    other = make_version(session, org, "Другой")
    workflow = session.get(Workflow, make_version(session, org).workflow_id)
    session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    workflow.published_version_id = other.id
    with pytest.raises(IntegrityError) as error:
        session.flush()
    assert isinstance(error.value.orig, ForeignKeyViolation)
