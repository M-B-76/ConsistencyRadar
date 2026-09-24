from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)


def test_analysis_run_is_queued_and_can_be_read():
    project = client.post("/api/projects", json={"name": "Run test"}).json()

    response = client.post(
        f"/api/projects/{project['id']}/analysis-runs?provider=deterministic"
    )

    assert response.status_code == 202
    run = response.json()
    assert run["project_id"] == project["id"]
    assert run["status"] in {"queued", "running", "completed"}

    stored = client.get(
        f"/api/projects/{project['id']}/analysis-runs/{run['id']}"
    )
    assert stored.status_code == 200
