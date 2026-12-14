"""Workflow execution API routes."""

from datetime import datetime, timezone
import logging
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.browser import stop_all_observers
from app.api.workflows import router as workflows_router
from app.database import get_db
from app.models.workflow import Workflow
from app.models.workflow_execution import WorkflowExecution
from app.schemas.workflow_execution import (
    WorkflowExecutionCreate,
    WorkflowExecutionList,
    WorkflowExecutionRead,
    WorkflowExecutionStatus,
)
from app.services.workflow_execution_service import (
    cancel_execution,
    get_execution_service,
    start_execution,
    stop_all_executions,
)

router = APIRouter(prefix="/api/v1/executions", tags=["executions"])
logger = logging.getLogger(__name__)


@router.post(
    "/workflows/{workflow_id}",
    response_model=WorkflowExecutionRead,
    status_code=status.HTTP_201_CREATED,
)
async def execute_workflow(
    workflow_id: int,
    payload: WorkflowExecutionCreate,
    db: Session = Depends(get_db),
) -> WorkflowExecution:
    """Start executing a saved workflow with the supplied variable values."""
    workflow = db.get(Workflow, workflow_id)
    if workflow is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    if workflow.platform != "browser":
        raise HTTPException(
            status_code=409,
            detail="Execution is currently supported for browser workflows only",
        )

    execution = WorkflowExecution(
        workflow_id=workflow_id,
        status="pending",
        variables=payload.variables,
        current_step=0,
        total_steps=len(workflow.steps),
    )
    db.add(execution)
    db.commit()
    db.refresh(execution)

    try:
        await start_execution(execution.id, payload.variables)
    except Exception as exc:
        logger.exception("Could not start execution for workflow %s", workflow_id)
        execution.status = "failed"
        execution.error_message = str(exc)
        execution.completed_at = datetime.now(timezone.utc)
        db.add(execution)
        db.commit()
        raise HTTPException(
            status_code=503,
            detail="Could not start workflow execution. Check that Playwright Chromium is installed.",
        ) from exc

    return execution


@router.get("/{execution_id}", response_model=WorkflowExecutionRead)
def get_execution(execution_id: int, db: Session = Depends(get_db)) -> WorkflowExecution:
    """Get the current status and results of a workflow execution."""
    execution = db.get(WorkflowExecution, execution_id)
    if execution is None:
        raise HTTPException(status_code=404, detail="Execution not found")
    return execution


@router.get("", response_model=list[WorkflowExecutionList])
def list_executions(
    search: str | None = Query(default=None, max_length=120),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[WorkflowExecution]:
    """List past workflow executions, newest first."""
    statement = (
        select(WorkflowExecution)
        .join(Workflow, WorkflowExecution.workflow_id == Workflow.id)
        .order_by(WorkflowExecution.started_at.desc(), WorkflowExecution.id.desc())
    )
    if search and search.strip():
        statement = statement.where(Workflow.name.ilike(f"%{search.strip()}%"))
    statement = statement.offset(offset).limit(limit)
    rows = list(db.scalars(statement).all())
    return [
        WorkflowExecutionList(
            id=row.id,
            workflow_id=row.workflow_id,
            workflow_name=row.workflow.name if row.workflow else "",
            status=row.status,
            started_at=row.started_at,
            completed_at=row.completed_at,
        )
        for row in rows
    ]


@router.post("/{execution_id}/cancel", response_model=WorkflowExecutionRead)
def cancel_execution_endpoint(
    execution_id: int, db: Session = Depends(get_db)
) -> WorkflowExecution:
    """Request cancellation of a running execution."""
    execution = db.get(WorkflowExecution, execution_id)
    if execution is None:
        raise HTTPException(status_code=404, detail="Execution not found")
    if execution.status not in {"pending", "running"}:
        raise HTTPException(
            status_code=409, detail=f"Cannot cancel a {execution.status} execution"
        )
    cancelled = cancel_execution(execution_id)
    if not cancelled:
        raise HTTPException(
            status_code=409, detail="Execution is not currently running"
        )
    return execution
