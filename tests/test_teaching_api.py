from datetime import datetime, timezone
from uuid import uuid4
from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from app.database import Base, get_db
from app.main import app
from app.models import RecordedEvent, TeachingSession, Workflow  # noqa: F401


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override() -> Generator[Session, None, None]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    engine.dispose()


def test_teaching_lifecycle_events_and_redaction(client: TestClient) -> None:
    denied = client.post("/api/v1/teaching-sessions", json={"consent_confirmed": False})
    assert denied.status_code == 422
    created = client.post("/api/v1/teaching-sessions", json={
        "platform": "browser", "target_context": {"name": "Sample CRM"}, "consent_confirmed": True,
    })
    assert created.status_code == 201
    session_id = created.json()["id"]
    event = {"event_id": str(uuid4()), "sequence": 1, "timestamp": datetime.now(timezone.utc).isoformat(),
        "event_type": "input", "application_context": {"name": "Sample CRM"},
        "target": {"role": "textbox", "name": "Password"},
        "input": {"kind": "password", "value": "do-not-store"}}
    saved = client.post(f"/api/v1/teaching-sessions/{session_id}/events", json=[event])
    assert saved.status_code == 200
    assert saved.json()["events"][0]["input"]["value"] is None
    assert saved.json()["events"][0]["input"]["redacted"] is True
    assert client.post(f"/api/v1/teaching-sessions/{session_id}/events", json=[event]).status_code == 200
    assert len(client.get(f"/api/v1/teaching-sessions/{session_id}").json()["events"]) == 1
    sensitive_label = {"event_id": str(uuid4()), "sequence": 1, "timestamp": datetime.now(timezone.utc).isoformat(),
        "event_type": "input", "target": {"name": "Credit Card Number", "role": "textbox"},
        "input": {"kind": "text", "value": "4111111111111111"}}
    redacted_label = client.post(f"/api/v1/teaching-sessions/{session_id}/events", json=[sensitive_label])
    assert redacted_label.status_code == 200
    assert redacted_label.json()["events"][1]["input"]["value"] is None
    assert redacted_label.json()["events"][1]["input"]["redacted"] is True
    assert client.post(f"/api/v1/teaching-sessions/{session_id}/pause").json()["status"] == "paused"
    assert client.post(f"/api/v1/teaching-sessions/{session_id}/resume").json()["status"] == "recording"
    finished = client.post(f"/api/v1/teaching-sessions/{session_id}/finish")
    assert finished.json()["status"] == "finished"
    assert finished.json()["ended_at"] is not None
    assert client.post(f"/api/v1/teaching-sessions/{session_id}/events", json=[]).status_code == 409


def test_teaching_allocates_monotonic_sequences_after_page_reload(client: TestClient) -> None:
    session = client.post("/api/v1/teaching-sessions", json={"consent_confirmed": True}).json()
    event = {"event_id": str(uuid4()), "sequence": 2, "timestamp": datetime.now(timezone.utc).isoformat(), "event_type": "click"}
    first = client.post(f"/api/v1/teaching-sessions/{session['id']}/events", json=[event])
    assert first.status_code == 200
    assert first.json()["events"][0]["sequence"] == 1
    event["event_id"], event["sequence"] = str(uuid4()), 1
    second = client.post(f"/api/v1/teaching-sessions/{session['id']}/events", json=[event])
    assert second.status_code == 200
    assert [item["sequence"] for item in second.json()["events"]] == [1, 2]


@pytest.mark.parametrize(("label", "value", "variable", "platform"), [
    ("Customer Name", "Amina Yusuf", "customer_name", "browser"),
    ("Phone Number", "+2348012345678", "phone_number", "windows"),
    ("Email Address", "amina@example.test", "email", "android"),
])
def test_rule_inference_creates_reviewable_idempotent_workflow_draft(
    client: TestClient, label: str, value: str, variable: str, platform: str
) -> None:
    session = client.post("/api/v1/teaching-sessions", json={
        "platform": platform, "target_context": {}, "consent_confirmed": True,
    }).json()
    session_id = session["id"]
    context = {"platform": "browser", "name": "Sample CRM", "page_url": "https://example.test/customers"}
    events = [
        {"event_id": str(uuid4()), "sequence": 1, "timestamp": datetime.now(timezone.utc).isoformat(),
         "event_type": "click", "application_context": context, "target": {"role": "button", "name": "Add Customer"}},
        {"event_id": str(uuid4()), "sequence": 2, "timestamp": datetime.now(timezone.utc).isoformat(),
         "event_type": "input", "application_context": context, "target": {"role": "textbox", "name": label},
         "input": {"kind": "text", "value": value}},
        {"event_id": str(uuid4()), "sequence": 3, "timestamp": datetime.now(timezone.utc).isoformat(),
         "event_type": "click", "application_context": context, "target": {"role": "button", "name": "Save"}},
    ]
    assert client.post(f"/api/v1/teaching-sessions/{session_id}/events", json=events).status_code == 200
    assert client.post(f"/api/v1/teaching-sessions/{session_id}/finish").status_code == 200

    draft_response = client.post(f"/api/v1/teaching-sessions/{session_id}/draft-workflow")
    assert draft_response.status_code == 200
    draft = draft_response.json()
    assert [step["order"] for step in draft["steps"]] == [1, 2, 3]
    input_step = draft["steps"][1]
    assert input_step["variable_name"] == variable
    assert input_step["value"] == f"{{{{{variable}}}}}"
    assert input_step["observed_value"] == value
    assert input_step["target_role"] == "textbox"
    assert draft["report"]["source_event_count"] == 3
    assert draft["platform"] == platform
    assert client.post(f"/api/v1/teaching-sessions/{session_id}/draft-workflow").json()["id"] == draft["id"]

    editable = {key: draft[key] for key in ("name", "description", "platform", "application_name", "report")}
    editable["name"] = "Reviewed customer workflow"
    editable["steps"] = draft["steps"]
    editable["steps"][0]["target"] = "Open customer form"
    updated = client.put(f"/api/v1/teaching-sessions/{session_id}/draft-workflow", json=editable)
    assert updated.status_code == 200
    assert updated.json()["name"] == "Reviewed customer workflow"

    saved = client.post(f"/api/v1/teaching-sessions/{session_id}/draft-workflow/save")
    assert saved.status_code == 201
    assert saved.json()["name"] == "Reviewed customer workflow"
    assert saved.json()["steps"][0]["target"] == "Open customer form"
    assert saved.json()["steps"][1]["variable_name"] == variable
    assert saved.json()["steps"][1]["value"] == f"{{{{{variable}}}}}"
    repeated_save = client.post(f"/api/v1/teaching-sessions/{session_id}/draft-workflow/save")
    assert repeated_save.status_code == 201
    assert repeated_save.json()["id"] == saved.json()["id"]
    session_after_save = client.get(f"/api/v1/teaching-sessions/{session_id}").json()
    assert session_after_save["events"][1]["input"]["value"] == value


def test_workflow_draft_requires_finished_session_and_valid_review(client: TestClient) -> None:
    session = client.post("/api/v1/teaching-sessions", json={"consent_confirmed": True}).json()
    path = f"/api/v1/teaching-sessions/{session['id']}/draft-workflow"
    assert client.post(path).status_code == 409
    client.post(f"/api/v1/teaching-sessions/{session['id']}/finish")
    draft = client.post(path).json()
    draft["steps"] = [{
        "step_key": "manual-step", "order": 1, "action": "input", "target": "Name",
        "target_role": None, "target_label": None, "value": "", "observed_value": "",
        "variable_name": None, "is_variable": False, "direction": None, "distance": None,
        "url": None, "source_event_ids": [], "event_sequence": None, "event_timestamp": None,
        "page_url": None, "confidence": 1, "review_reason": None,
    }]
    editable = {key: draft[key] for key in ("name", "description", "platform", "application_name", "report")}
    editable["steps"] = draft["steps"]
    assert client.put(path, json=editable).status_code == 200
    assert client.post(f"{path}/save").status_code == 422


def test_inference_report_records_excluded_sensitive_and_uncertain_events(client: TestClient) -> None:
    session = client.post("/api/v1/teaching-sessions", json={"consent_confirmed": True}).json()
    session_id = session["id"]
    events = [
        {"event_id": str(uuid4()), "sequence": 1, "timestamp": datetime.now(timezone.utc).isoformat(),
         "event_type": "input", "target": {"name": "Password", "role": "textbox"},
         "input": {"kind": "password", "value": "never-store-this"}},
        {"event_id": str(uuid4()), "sequence": 2, "timestamp": datetime.now(timezone.utc).isoformat(),
         "event_type": "click", "target": {"role": "button"}},
    ]
    client.post(f"/api/v1/teaching-sessions/{session_id}/events", json=events)
    client.post(f"/api/v1/teaching-sessions/{session_id}/finish")
    draft = client.post(f"/api/v1/teaching-sessions/{session_id}/draft-workflow").json()
    assert len(draft["steps"]) == 1
    assert draft["steps"][0]["confidence"] < 0.6
    assert draft["report"]["ignored_event_count"] == 1
    assert "Sensitive or unavailable input was excluded" in draft["report"]["ignored_events"][0]["reason"]
    assert any("low target confidence" in warning for warning in draft["report"]["warnings"])
    stored = client.get(f"/api/v1/teaching-sessions/{session_id}").json()
    assert stored["events"][0]["input"]["value"] is None
