from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.schemas.events import NormalizedWorkflowEvent


def test_normalized_event_accepts_android_and_windows_context() -> None:
    for platform in ("android", "windows"):
        event = NormalizedWorkflowEvent.model_validate({
            "action_type": "click",
            "target_label": "Save",
            "application_context": {"platform": platform, "application_name": "Example"},
            "timestamp": datetime.now(timezone.utc),
            "confidence": 0.92,
        })

        assert event.application_context.platform.value == platform
        assert event.action_type.value == "click"


def test_normalized_event_rejects_invalid_confidence() -> None:
    with pytest.raises(ValidationError):
        NormalizedWorkflowEvent.model_validate({
            "action_type": "click",
            "application_context": {"platform": "windows"},
            "timestamp": datetime.now(timezone.utc),
            "confidence": 1.2,
        })
