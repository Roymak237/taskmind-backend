from datetime import datetime
from enum import Enum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class TeachingPlatform(str, Enum):
    BROWSER = "browser"
    WINDOWS = "windows"
    ANDROID = "android"


class SessionStatus(str, Enum):
    RECORDING = "recording"
    PAUSED = "paused"
    FINISHED = "finished"


class TeachingSessionCreate(BaseModel):
    platform: TeachingPlatform = TeachingPlatform.BROWSER
    target_context: dict[str, Any] = Field(default_factory=dict)
    consent_confirmed: bool


class EventInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: UUID
    sequence: int = Field(ge=1)
    timestamp: datetime
    event_type: str = Field(pattern="^(click|input|navigation|selection|scroll)$")
    application_context: dict[str, Any] = Field(default_factory=dict)
    target: dict[str, Any] = Field(default_factory=dict)
    input: dict[str, Any] = Field(default_factory=dict)
    screenshot_ref: str | None = Field(default=None, max_length=500)
    capture_capabilities: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("input")
    @classmethod
    def redact_sensitive_input(cls, value: dict[str, Any]) -> dict[str, Any]:
        kind = str(value.get("kind", "none")).lower()
        if kind in {"password", "secret", "credential"} or value.get("sensitive") is True:
            return {"kind": kind, "value": None, "redacted": True}
        if "value" in value and not isinstance(value["value"], (str, int, float, bool, type(None))):
            raise ValueError("Input value must be a scalar")
        return value

    @model_validator(mode="after")
    def redact_sensitive_target(self) -> "EventInput":
        target_name = " ".join(str(self.target.get(key, "")) for key in ("name", "label", "id"))
        sensitive_target = any(token in target_name.lower() for token in (
            "password", "secret", "token", "credential", "credit card", "card number",
            "cc-number", "cvv", "cvc", "security code", "ssn",
        ))
        if self.event_type == "input" and sensitive_target:
            self.input = {"kind": "sensitive", "value": None, "redacted": True}
        return self


class TeachingEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)
    event_id: str = Field(validation_alias="id")
    sequence: int
    timestamp: datetime
    event_type: str
    application_context: dict[str, Any]
    target: dict[str, Any]
    input: dict[str, Any] = Field(validation_alias="input_data")
    screenshot_ref: str | None
    capture_capabilities: list[str]


class TeachingSessionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    platform: TeachingPlatform
    target_context: dict[str, Any]
    status: SessionStatus
    consent_record: dict[str, Any]
    started_at: datetime
    ended_at: datetime | None
    events: list[TeachingEventRead]
