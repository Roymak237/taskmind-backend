from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.workflow import WorkflowAction, WorkflowPlatform


class InferredStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_key: str = Field(min_length=1, max_length=80)
    order: int = Field(ge=1)
    action: WorkflowAction
    target: str | None = Field(default=None, max_length=300)
    target_role: str | None = Field(default=None, max_length=80)
    target_label: str | None = Field(default=None, max_length=300)
    value: str | None = Field(default=None, max_length=2000)
    observed_value: str | None = Field(default=None, max_length=2000)
    variable_name: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{0,63}$")
    is_variable: bool = False
    direction: str | None = None
    distance: int | None = Field(default=None, ge=1, le=10000)
    url: str | None = Field(default=None, max_length=2000)
    source_event_ids: list[str] = Field(default_factory=list, max_length=100)
    event_sequence: int | None = Field(default=None, ge=1)
    event_timestamp: datetime | None = None
    page_url: str | None = Field(default=None, max_length=2000)
    confidence: float = Field(ge=0, le=1)
    review_reason: str | None = Field(default=None, max_length=500)

    @field_validator("target", "target_role", "target_label", "value", "observed_value", "variable_name", "direction", "url", "review_reason", "page_url")
    @classmethod
    def strip_text(cls, value: str | None) -> str | None:
        return value.strip() if value is not None else None

    @model_validator(mode="after")
    def validate_variable(self) -> "InferredStep":
        if self.is_variable:
            if self.action != WorkflowAction.INPUT or self.variable_name is None:
                raise ValueError("Only input steps with a variable name can be marked variable")
            if self.value != f"{{{{{self.variable_name}}}}}":
                raise ValueError("Variable input values must use their matching {{variable_name}} placeholder")
        elif self.variable_name is not None:
            raise ValueError("Unmarked steps cannot retain a variable name")
        return self


class InferenceReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_event_count: int = Field(ge=0)
    inferred_step_count: int = Field(ge=0)
    ignored_event_count: int = Field(ge=0)
    page_context_count: int = Field(ge=0)
    missing_sequences: list[int] = Field(default_factory=list, max_length=1000)
    warnings: list[str] = Field(default_factory=list, max_length=100)
    ignored_events: list[dict[str, Any]] = Field(default_factory=list, max_length=1000)


class DraftWorkflowFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    platform: WorkflowPlatform
    application_name: str = Field(min_length=1, max_length=160)
    steps: list[InferredStep] = Field(max_length=100)
    report: InferenceReport

    @field_validator("name", "application_name")
    @classmethod
    def trim_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be blank")
        return value

    @field_validator("description")
    @classmethod
    def trim_description(cls, value: str | None) -> str | None:
        return value.strip() or None if value is not None else None

    @field_validator("steps")
    @classmethod
    def validate_order(cls, steps: list[InferredStep]) -> list[InferredStep]:
        orders = [step.order for step in steps]
        if orders != list(range(1, len(steps) + 1)):
            raise ValueError("Draft steps must be ordered consecutively starting at 1")
        return steps


class DraftWorkflowUpdate(DraftWorkflowFields):
    pass


class WorkflowDraftRead(DraftWorkflowFields):
    id: int
    session_id: str
    status: str
    workflow_id: int | None
    created_at: datetime
    updated_at: datetime
    model_config = ConfigDict(from_attributes=True, extra="forbid")
