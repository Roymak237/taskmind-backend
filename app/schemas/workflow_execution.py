from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class WorkflowExecutionStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class WorkflowExecutionStepResult(BaseModel):
    step: int
    action: str
    status: str  # ok | failed | skipped
    message: str | None = None
    screenshot: str | None = None
    duration_ms: int | None = None


class WorkflowExecutionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    variables: dict[str, str] = Field(default_factory=dict)


class WorkflowExecutionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    workflow_id: int
    status: str
    variables: dict[str, Any]
    current_step: int
    total_steps: int
    error_message: str | None
    error_step: int | None
    started_at: datetime
    completed_at: datetime | None
    step_results: list[dict[str, Any]]


class WorkflowExecutionList(BaseModel):
    id: int
    workflow_id: int
    workflow_name: str
    status: str
    started_at: datetime
    completed_at: datetime | None
