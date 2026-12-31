from pathlib import Path
from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.main import create_app


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test.db"
    settings = Settings(database_url=f"sqlite:///{db_file.as_posix()}", app_env="test")
    app = create_app(settings)
    with TestClient(app) as tc:
        yield tc


def test_health_and_readiness(client: TestClient):
    h = client.get("/healthz")
    assert h.status_code == 200
    assert h.json()["status"] == "ok"
    assert "X-Request-ID" in h.headers

    r = client.get("/readyz")
    assert r.status_code == 200
    assert r.json()["status"] == "ready"


def test_project_crud_and_duplicate_conflict(client: TestClient):
    p = client.post("/api/v1/projects", json={"name": "Frontend", "description": "Web app"})
    assert p.status_code == 201
    project = p.json()
    assert project["name"] == "Frontend"

    dup = client.post("/api/v1/projects", json={"name": "Frontend"})
    assert dup.status_code == 409

    listed = client.get("/api/v1/projects")
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    deleted = client.delete(f"/api/v1/projects/{project['id']}")
    assert deleted.status_code == 204
    assert client.delete(f"/api/v1/projects/{project['id']}").status_code == 404


def test_task_lifecycle_filters_and_summary(client: TestClient):
    pid = client.post("/api/v1/projects", json={"name": "Core API"}).json()["id"]

    t1 = client.post(
        "/api/v1/tasks",
        json={
            "project_id": pid,
            "title": "Add auth middleware",
            "description": "JWT validation",
            "priority": "high",
            "status": "in_progress",
        },
    )
    assert t1.status_code == 201
    task1 = t1.json()

    t2 = client.post(
        "/api/v1/tasks",
        json={
            "project_id": pid,
            "title": "Write OpenAPI examples",
            "priority": "low",
            "status": "done",
        },
    )
    assert t2.status_code == 201

    # Filter by status
    in_prog = client.get("/api/v1/tasks", params={"status": "in_progress"}).json()
    assert in_prog["total"] == 1
    assert in_prog["items"][0]["id"] == task1["id"]

    # Search
    search = client.get("/api/v1/tasks", params={"q": "JWT"}).json()
    assert search["total"] == 1
    assert search["items"][0]["title"] == "Add auth middleware"

    # Update task
    upd = client.patch(
        f"/api/v1/tasks/{task1['id']}",
        json={"status": "done", "priority": "medium"},
    )
    assert upd.status_code == 200
    assert upd.json()["status"] == "done"
    assert upd.json()["priority"] == "medium"

    # Summary reflects 100% completion
    summary = client.get("/api/v1/summary").json()
    assert summary["total_projects"] == 1
    assert summary["total_tasks"] == 2
    assert summary["by_status"]["done"] == 2
    assert summary["completion_percent"] == 100.0

    # Delete project cascades tasks
    assert client.delete(f"/api/v1/projects/{pid}").status_code == 204
    assert client.get("/api/v1/tasks").json()["total"] == 0


def test_task_validation_and_missing_project(client: TestClient):
    missing = client.post("/api/v1/tasks", json={"project_id": 999, "title": "Orphan"})
    assert missing.status_code == 404

    invalid = client.post("/api/v1/tasks", json={"project_id": 1, "title": ""})
    assert invalid.status_code == 422
