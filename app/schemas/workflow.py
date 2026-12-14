from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class WorkflowPlatform(str, Enum):
    ANDROID = "android"
    WINDOWS = "windows"
    BROWSER = "browser"


class WorkflowStatus(str, Enum):
    ACTIVE = "active"
    PAUSED = "paused"
    ARCHIVED = "archived"


class WorkflowAction(str, Enum):
    CLICK = "click"
    INPUT = "input"
    SCROLL = "scroll"
    NAVIGATE = "navigate"


class WorkflowStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order: int = Field(ge=1)
    action: WorkflowAction
    target: str | None = Field(default=None, max_length=300)
    target_role: str | None = Field(default=None, max_length=80)
    target_label: str | None = Field(default=None, max_length=300)
    value: str | None = Field(default=None, max_length=2000)
    variable_name: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{0,63}$")
    direction: str | None = None
    distance: int | None = Field(default=None, ge=1, le=10000)
    url: str | None = Field(default=None, max_length=2000)

    @field_validator("target", "target_role", "target_label", "value", "direction", "url")
    @classmethod
    def strip_optional_text(cls, value: str | None) -> str | None:
        return value.strip() if value is not None else None

    @model_validator(mode="after")
    def validate_action_fields(self) -> "WorkflowStep":
        if self.action == WorkflowAction.CLICK and not self.target:
            raise ValueError("Click steps require a target")
        if self.action == WorkflowAction.INPUT:
            if not self.target:
                raise ValueError("Input steps require a target")
            if self.value is None or self.value == "":
                raise ValueError("Input steps require a value")
        if self.action == WorkflowAction.SCROLL:
            if self.direction not in {"up", "down", "left", "right"}:
                raise ValueError("Scroll direction must be up, down, left, or right")
        if self.action == WorkflowAction.NAVIGATE and not self.url:
            raise ValueError("Navigate steps require a URL")
        if self.variable_name is not None:
            if self.action != WorkflowAction.INPUT:
                raise ValueError("Variable names can only be used by input steps")
            if self.value != f"{{{{{self.variable_name}}}}}":
                raise ValueError("Variable input values must match the variable name placeholder")
        return self


def validate_step_order(steps: list[WorkflowStep]) -> list[WorkflowStep]:
    actual = [step.order for step in steps]
    expected = list(range(1, len(steps) + 1))
    if actual != expected:
        raise ValueError("Steps must be ordered consecutively starting at 1")
    return steps


class WorkflowFields(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    platform: WorkflowPlatform
    application_name: str = Field(min_length=1, max_length=160)
    status: WorkflowStatus = WorkflowStatus.ACTIVE
    steps: list[WorkflowStep] = Field(min_length=1, max_length=100)

    @field_validator("name", "application_name")
    @classmethod
    def required_text_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be blank")
        return value

    @field_validator("description")
    @classmethod
    def normalize_description(cls, value: str | None) -> str | None:
        return value.strip() or None if value is not None else None

    @field_validator("steps")
    @classmethod
    def ordered_steps(cls, steps: list[WorkflowStep]) -> list[WorkflowStep]:
        return validate_step_order(steps)


class WorkflowCreate(WorkflowFields):
    pass


class WorkflowUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    platform: WorkflowPlatform | None = None
    application_name: str | None = Field(default=None, min_length=1, max_length=160)
    status: WorkflowStatus | None = None
    steps: list[WorkflowStep] | None = Field(default=None, min_length=1, max_length=100)

    @field_validator("name", "application_name")
    @classmethod
    def update_required_text_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            raise ValueError("This field cannot be null")
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be blank")
        return value

    @field_validator("platform", "status", "steps")
    @classmethod
    def update_required_value_not_null(cls, value: Any) -> Any:
        if value is None:
            raise ValueError("This field cannot be null")
        return value

    @field_validator("description")
    @classmethod
    def update_description(cls, value: str | None) -> str | None:
        return value.strip() or None if value is not None else None

    @field_validator("steps")
    @classmethod
    def update_step_order(cls, steps: list[WorkflowStep] | None) -> list[WorkflowStep] | None:
        return validate_step_order(steps) if steps is not None else None


class WorkflowRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None
    platform: WorkflowPlatform
    application_name: str
    status: WorkflowStatus
    steps: list[WorkflowStep]
    created_at: datetime
    updated_at: datetime
    last_executed_at: datetime | None
