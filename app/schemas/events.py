from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class Platform(str, Enum):
    ANDROID = "android"
    WINDOWS = "windows"
    BROWSER = "browser"


class ActionType(str, Enum):
    CLICK = "click"
    INPUT = "input"
    NAVIGATION = "navigation"
    SELECTION = "selection"
    SCROLL = "scroll"


class ApplicationContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    platform: Platform
    application_id: str | None = None
    application_name: str | None = None
    page_url: str | None = None


class NormalizedWorkflowEvent(BaseModel):
    """Shared normalized event contract used by supported observation adapters."""

    model_config = ConfigDict(extra="forbid")

    action_type: ActionType
    target: str | None = None
    target_role: str | None = None
    target_label: str | None = None
    application_context: ApplicationContext
    input_value: str | None = None
    variable_name: str | None = None
    timestamp: datetime
    screenshot_reference: str | None = None
    confidence: float = Field(ge=0.0, le=1.0)
