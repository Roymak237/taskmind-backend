from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models.workflow import Workflow  # noqa: F401


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    test_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=test_engine)
    test_session = sessionmaker(bind=test_engine, autoflush=False, autocommit=False)

    def override_get_db() -> Generator[Session, None, None]:
        session = test_session()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    test_engine.dispose()


def workflow_payload(name: str = "Register Customer", platform: str = "browser") -> dict:
    return {
        "name": name,
        "description": "Creates a customer record.",
        "platform": platform,
        "application_name": "Customer Portal",
        "steps": [
            {"order": 1, "action": "click", "target": "Add Customer"},
            {"order": 2, "action": "input", "target": "Name", "value": "{{customer_name}}"},
            {"order": 3, "action": "scroll", "direction": "down", "distance": 300},
            {"order": 4, "action": "navigate", "url": "https://example.com/customers"},
        ],
    }


def test_workflow_create_list_search_filter_get_update_delete(client: TestClient) -> None:
    created = client.post("/workflows", json=workflow_payload())
    assert created.status_code == 201
    workflow = created.json()
    workflow_id = workflow["id"]
    assert workflow["steps"][1]["value"] == "{{customer_name}}"
    assert workflow["last_executed_at"] is None

    windows = client.post("/workflows", json=workflow_payload("Open Reports", "windows"))
    assert windows.status_code == 201

    listed = client.get("/workflows")
    assert listed.status_code == 200
    assert len(listed.json()) == 2
    assert len(client.get("/workflows", params={"search": "customer"}).json()) == 1
    assert len(client.get("/workflows", params={"platform": "windows"}).json()) == 1

    fetched = client.get(f"/workflows/{workflow_id}")
    assert fetched.status_code == 200
    assert fetched.json()["name"] == "Register Customer"

    updated = client.put(f"/workflows/{workflow_id}", json={"name": "Register a Customer"})
    assert updated.status_code == 200
    assert updated.json()["name"] == "Register a Customer"
    assert updated.json()["description"] == "Creates a customer record."

    deleted = client.delete(f"/workflows/{workflow_id}")
    assert deleted.status_code == 204
    assert client.get(f"/workflows/{workflow_id}").status_code == 404


@pytest.mark.parametrize(
    "payload",
    [
        {**workflow_payload(), "platform": "linux"},
        {**workflow_payload(), "name": "   "},
        {**workflow_payload(), "steps": []},
        {**workflow_payload(), "steps": [
            {"order": 2, "action": "click", "target": "Save"},
        ]},
        {**workflow_payload(), "steps": [
            {"order": 1, "action": "click"},
        ]},
    ],
)
def test_invalid_workflow_input_returns_422(client: TestClient, payload: dict) -> None:
    response = client.post("/workflows", json=payload)
    assert response.status_code == 422


def test_update_rejects_out_of_order_steps(client: TestClient) -> None:
    created = client.post("/workflows", json=workflow_payload())
    workflow_id = created.json()["id"]

    response = client.put(f"/workflows/{workflow_id}", json={
        "steps": [
            {"order": 2, "action": "click", "target": "Save"},
            {"order": 1, "action": "click", "target": "Cancel"},
        ]
    })

    assert response.status_code == 422
